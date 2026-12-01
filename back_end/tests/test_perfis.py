from datetime import datetime, timedelta

import pytest

from services.analise import analisar_lote
from services.perfis import carregar_modelo, features_da_viagem, perfil_do_lote

# Faixa e inicio proprios deste arquivo: como o test_analise.py, estes testes
# chamam os servicos direto, sem banco, por isso nao usam o tests/auxiliares.py.
FAIXA_UVA = {"temp_min_c": 0.0, "temp_max_c": 2.0, "umidade_min_pct": 85.0, "umidade_max_pct": 95.0}
INICIO = datetime(2026, 10, 24, 9, 0, 0)
PASSO_MIN = 5
HORAS = 48


def leitura(minutos, temperatura, luminosidade=None):
    """Cria uma leitura a 'minutos' do inicio da viagem."""
    return {
        "data_hora": INICIO + timedelta(minutes=minutos),
        "temperatura_c": temperatura,
        "umidade_pct": 90.0,
        "luminosidade_lux": luminosidade,
    }


def viagem(temperatura_em, luz_em=lambda minutos: 4.0):
    """48 h de leituras a cada 5 min; temperatura e luz dadas por funcoes do minuto."""
    leituras = []
    for minutos in range(0, HORAS * 60 + 1, PASSO_MIN):
        leituras.append(leitura(minutos, temperatura_em(minutos), luz_em(minutos)))
    return leituras


def grupo_com_maior(feature):
    """
    Id do grupo cujo centroide tem o maior valor da feature. Assim os testes
    nao dependem do numero que o K-Means deu a cada grupo no treino.
    """
    grupos = carregar_modelo()["grupos"]
    return max(grupos, key=lambda grupo: grupo["centroide"][feature])["id"]


def viagem_com_frio():
    """Termostato desregulado: a partir da hora 10 a temperatura cai ate -3 C."""
    def temperatura(minutos):
        horas = minutos / 60
        if horas < 10:
            return 1.0
        return max(-3.0, 1.0 - 0.25 * (horas - 10))
    return viagem(temperatura)


def viagem_com_aberturas_de_porta():
    """Oito aberturas de 15 min espalhadas; em cada uma a luz acende e a carga esquenta."""
    aberturas = [180 * (i + 1) for i in range(8)]

    def porta_aberta(minutos):
        return any(inicio <= minutos < inicio + 15 for inicio in aberturas)

    def temperatura(minutos):
        return 4.0 if porta_aberta(minutos) else 1.0

    def luz(minutos):
        return 640.0 if porta_aberta(minutos) else 4.0

    return viagem(temperatura, luz)


def test_viagem_com_frio_cai_no_perfil_de_frio():
    perfil = perfil_do_lote(viagem_com_frio(), FAIXA_UVA)
    assert perfil is not None
    assert perfil["id"] == grupo_com_maior("fracao_frio")


def test_viagem_com_aberturas_de_porta_cai_no_perfil_de_manuseio():
    perfil = perfil_do_lote(viagem_com_aberturas_de_porta(), FAIXA_UVA)
    assert perfil is not None
    assert perfil["id"] == grupo_com_maior("fracao_fora_com_porta")


def test_frio_e_porta_caem_em_perfis_diferentes():
    frio = perfil_do_lote(viagem_com_frio(), FAIXA_UVA)
    porta = perfil_do_lote(viagem_com_aberturas_de_porta(), FAIXA_UVA)
    assert frio["id"] != porta["id"]
    assert frio["rotulo"] != porta["rotulo"]


def test_viagem_sem_desvio_nao_tem_perfil():
    assert perfil_do_lote(viagem(lambda minutos: 1.0), FAIXA_UVA) is None


def test_features_de_composicao_da_viagem_com_porta():
    features = features_da_viagem(viagem_com_aberturas_de_porta(), FAIXA_UVA)
    assert features["fracao_frio"] == 0.0
    # Toda leitura fora da faixa aconteceu com a porta aberta.
    assert round(features["fracao_fora_com_porta"], 6) == 1.0
    assert round(features["aberturas_por_dia"], 6) == 4.0
    # As features da API sao exatamente as do modelo, na mesma quantidade.
    assert sorted(features) == sorted(carregar_modelo()["features"])


def test_analise_do_lote_traz_o_perfil():
    analise = analisar_lote(viagem_com_frio(), FAIXA_UVA)
    frio = grupo_com_maior("fracao_frio")
    grupo = next(g for g in carregar_modelo()["grupos"] if g["id"] == frio)
    assert analise["perfil_id"] == frio
    assert analise["perfil_rotulo"] == grupo["rotulo"]
    assert analise["perfil_acao"] == grupo["acao_sugerida"]


def test_analise_sem_desvio_e_sem_dados_trazem_perfil_nulo():
    sem_desvio = analisar_lote(viagem(lambda minutos: 1.0), FAIXA_UVA)
    assert sem_desvio["perfil_id"] is None
    assert sem_desvio["perfil_rotulo"] is None
    assert sem_desvio["perfil_acao"] is None

    sem_dados = analisar_lote([], FAIXA_UVA)
    assert sem_dados["perfil_id"] is None
    assert sem_dados["perfil_rotulo"] is None
    assert sem_dados["perfil_acao"] is None


def test_lote_recebido_com_desvio_recebe_perfil():
    analise = analisar_lote(viagem_com_frio(), FAIXA_UVA, fase=3)
    assert analise["perfil_id"] == grupo_com_maior("fracao_frio")
    assert analise["perfil_rotulo"] is not None
    assert analise["perfil_acao"] is not None


@pytest.mark.parametrize("fase", [0, 1, 2])
def test_lote_antes_do_recebimento_nao_recebe_perfil(fase):
    # Mesmo desvio do teste acima: so a fase muda.
    analise = analisar_lote(viagem_com_frio(), FAIXA_UVA, fase=fase)
    assert analise["perfil_id"] is None
    assert analise["perfil_rotulo"] is None
    assert analise["perfil_acao"] is None
    # O resto da analise nao depende da fase.
    assert analise["nivel"] == analisar_lote(viagem_com_frio(), FAIXA_UVA, fase=3)["nivel"]
