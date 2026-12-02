"""
Cria tres lotes de demonstracao, cada um com 48 h de leituras de um tipo de
falha (frio, calor e aberturas de porta), para ver o perfil de falha no painel.

Usa a propria API v1, com o usuario e a senha do back_end/.env. Rode com a
API no ar, de dentro de back_end/:

    .venv\\Scripts\\python.exe scripts\\demo_perfis_de_falha.py

Cada execucao cria lotes NOVOS no banco local. Os dados sao ficticios.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import PLANTSYNC_SENHA, PLANTSYNC_USUARIO  # noqa: E402

API = "http://127.0.0.1:8000/api/v1/"
HORAS = 48
PASSO_MIN = 10


def frio(minuto, piso, teto):
    """Termostato desregulado: a partir da hora 10 cai 0,25 C por hora."""
    meio = (piso + teto) / 2
    horas = minuto / 60
    if horas < 10:
        return meio, 4.0
    return max(piso - 3.0, meio - 0.25 * (horas - 10)), 4.0


def calor(minuto, piso, teto):
    """Falha de refrigeracao: um episodio unico de 10 h acima do teto."""
    meio = (piso + teto) / 2
    if 20 * 60 <= minuto < 30 * 60:
        return teto + 5.0, 4.0
    return meio, 4.0


def porta(minuto, piso, teto):
    """Manuseio: oito aberturas de 20 min; a luz acende e a carga esquenta."""
    meio = (piso + teto) / 2
    aberta = any(inicio <= minuto < inicio + 20 for inicio in range(180, 1620, 180))
    return (teto + 2.0, 640.0) if aberta else (meio, 4.0)


CENARIOS = [
    ("frio", "Demo perfil: termostato (frio)", frio),
    ("calor", "Demo perfil: compressor (calor)", calor),
    ("porta", "Demo perfil: aberturas de porta", porta),
]


class Api:
    def __init__(self):
        self.http = requests.Session()

    def chamar(self, metodo, rota, dados=None):
        resposta = self.http.request(metodo, API + rota, json=dados, timeout=30)
        if resposta.status_code >= 400:
            sys.exit(f"[ERRO] {metodo} {rota} -> {resposta.status_code}: {resposta.text}")
        return resposta.json()

    def entrar(self):
        if not PLANTSYNC_USUARIO or not PLANTSYNC_SENHA:
            sys.exit("[ERRO] Preencha PLANTSYNC_USUARIO e PLANTSYNC_SENHA no back_end/.env.")
        sessao = self.chamar("POST", "login", {"usuario": PLANTSYNC_USUARIO, "senha": PLANTSYNC_SENHA})
        if "token" not in sessao:
            sys.exit("[ERRO] A conta tem 2FA ativo; este script nao faz o segundo fator.")
        empresa = next((e for e in sessao["empresas"] if "integrar" in e["permissoes"]), None)
        if empresa is None:
            sys.exit("[ERRO] A conta nao tem permissao para registrar leituras.")
        self.http.headers.update({"Authorization": f"Bearer {sessao['token']}",
                                  "X-Empresa-ID": str(empresa["id"])})
        return empresa["nome"]


def main():
    api = Api()
    try:
        requests.get(API.replace("v1/", "saude"), timeout=5)
    except requests.RequestException:
        sys.exit("[ERRO] A API nao respondeu em http://127.0.0.1:8000. Ligue-a antes.")

    print(f"[INFO ] Empresa: {api.entrar()}")
    uva = next(f for f in api.chamar("GET", "frutas") if f["id"] == "uva")
    agora = datetime.now(timezone.utc).replace(microsecond=0)
    inicio = agora - timedelta(hours=HORAS, minutes=30)
    carimbo = agora.strftime("%d/%m %H:%M")

    for nome, cliente, simular in CENARIOS:
        camara = api.chamar("POST", "ambientes", {"name": f"Camara demo {nome} {carimbo}",
                                                  "type": "camara"})["id"]
        sensor = api.chamar("POST", "sensores", {
            "name": f"Sensor demo {nome} {carimbo}", "type": "manual",
            "environmentId": camara, "effectiveAt": (inicio - timedelta(hours=1)).isoformat(),
        })["id"]
        lote = api.chamar("POST", "lotes", {
            "fruitId": uva["id"], "client": cliente, "destination": "Porto de Suape",
            "environmentId": camara, "preparedAt": inicio.isoformat(),
        })
        piso, teto = lote["range"]
        print(f"[INFO ] Lote {lote['id']} ({nome}): enviando leituras...", flush=True)
        for numero, minuto in enumerate(range(0, HORAS * 60 + 1, PASSO_MIN), start=1):
            temperatura, lux = simular(minuto, piso, teto)
            api.chamar("POST", f"sensores/{sensor}/leituras", {
                "entryId": numero,
                "measuredAt": (inicio + timedelta(minutes=15 + minuto)).isoformat(),
                "temperature": round(temperatura, 2), "humidity": 90.0, "lux": lux,
            })
        analise = api.chamar("GET", f"lotes/{lote['id']}/leituras?limit=1")["analysis"]
        print(f"        {analise['amostras']} leituras | graus-hora calor "
              f"{analise['graus_hora_acima']} frio {analise['graus_hora_abaixo']} | "
              f"perfil: {analise['perfil_rotulo']}")

    print("\n[OK   ] Abra o painel, va em Lotes e abra um dos lotes 'Demo perfil'.")


if __name__ == "__main__":
    main()
