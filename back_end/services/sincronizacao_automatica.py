"""Importador periódico do servidor, independente de sessões do painel."""

import logging
import math
import os
from threading import Event, Thread

from models.operacao import FonteSensor
from services.operacao_monitoramento import analisar_empresa, fontes_sincronizaveis, sincronizar_fonte
from services.thingspeak import SincronizacaoCancelada

log = logging.getLogger("plantsync.sincronizacao")


def intervalo_configurado():
    try:
        valor = float(os.getenv("PLANTSYNC_THINGSPEAK_SYNC_INTERVALO", "60"))
        if not math.isfinite(valor) or (valor != 0 and not 15 <= valor <= 3600):
            raise ValueError()
        return valor
    except ValueError:
        log.warning("Intervalo de sincronização inválido; usando 60 segundos.")
        return 60


class SincronizadorAutomatico:
    def __init__(self, fabrica_sessoes, intervalo=None, transporte=None):
        self.fabrica_sessoes = fabrica_sessoes
        self.intervalo = intervalo_configurado() if intervalo is None else intervalo
        self.transporte = transporte
        self.parada = Event()
        self.thread = None

    def ciclo(self):
        if self.intervalo <= 0 or self.parada.is_set():
            return
        with self.fabrica_sessoes() as sessao:
            fontes = list(sessao.execute(fontes_sincronizaveis().with_only_columns(
                FonteSensor.id, FonteSensor.empresa_id)))
        empresas = {empresa_id for _, empresa_id in fontes}
        for fonte_id, _ in fontes:
            if self.parada.is_set():
                break
            try:
                with self.fabrica_sessoes() as sessao:
                    sincronizar_fonte(sessao, fonte_id, cancelado=self.parada.is_set,
                                      transporte=self.transporte)
            except SincronizacaoCancelada:
                break
            except Exception:
                # Nunca registrar exceção/URL/chave do transporte.
                log.warning("Não foi possível sincronizar uma fonte de medição fonte_id=%s.", fonte_id)

        for empresa_id in sorted(empresas):
            if self.parada.is_set():
                break
            try:
                with self.fabrica_sessoes() as sessao:
                    analisar_empresa(sessao, empresa_id, cancelado=self.parada.is_set)
            except SincronizacaoCancelada:
                break
            except Exception:
                log.warning("Não foi possível analisar a empresa empresa_id=%s.", empresa_id)

    def executar(self):
        while not self.parada.is_set():
            try:
                self.ciclo()
            except Exception:
                log.warning("Não foi possível executar o ciclo de sincronização.")
            if self.parada.wait(self.intervalo):
                break

    def iniciar(self):
        if self.intervalo <= 0 or (self.thread and self.thread.is_alive()):
            return
        self.parada.clear()
        self.thread = Thread(target=self.executar, name="plantsync-thingspeak")
        self.thread.start()

    def parar(self):
        self.parada.set()
        if self.thread:
            # Timeout de inatividade de 15 s; aguardar a chamada corrente com segurança.
            # Aguardar sua conclusão garante que nenhum importador fica órfão.
            self.thread.join()
