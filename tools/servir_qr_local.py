"""Serve a página pública do PlantSync somente na rede local."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener
from urllib.parse import parse_qs, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "back_end"))
from services.conservacao_publica import documento_publico

FRONT = Path(__file__).resolve().parent.parent / "front_end"
API = "http://127.0.0.1:8000"
ARQUIVOS = {
    "/publico-lote.html": ("publico-lote.html", "text/html; charset=utf-8"),
    "/css/produto.css": ("css/produto.css", "text/css; charset=utf-8"),
    "/js/produto-publico.js": ("js/produto-publico.js", "text/javascript; charset=utf-8"),
    "/js/produto-api.js": ("js/produto-api.js", "text/javascript; charset=utf-8"),
    "/js/produto-texto.js": ("js/produto-texto.js", "text/javascript; charset=utf-8"),
    "/js/produto-monitor.js": ("js/produto-monitor.js", "text/javascript; charset=utf-8"),
    "/js/publico-paginacao.js": ("js/publico-paginacao.js", "text/javascript; charset=utf-8"),
    "/vendor/chart.umd.js": ("vendor/chart.umd.js", "text/javascript; charset=utf-8"),
    "/publico.html": ("publico.html", "text/html; charset=utf-8"),
    "/css/externas.css": ("css/externas.css", "text/css; charset=utf-8"),
    "/js/externas.js": ("js/externas.js", "text/javascript; charset=utf-8"),
    "/js/dados.js": ("js/dados.js", "text/javascript; charset=utf-8"),
    "/js/mapa-publico.js": ("js/mapa-publico.js", "text/javascript; charset=utf-8"),
    "/vendor/leaflet/leaflet.css": ("vendor/leaflet/leaflet.css", "text/css; charset=utf-8"),
    "/vendor/leaflet/leaflet.js": ("vendor/leaflet/leaflet.js", "text/javascript; charset=utf-8"),
    "/mapas/nordeste.geojson": ("mapas/nordeste.geojson", "application/geo+json"),
}
CODIGO = re.compile(r"/api/(?:publico/[A-Za-z0-9_-]{8}|v1/(?:publico|laudos)/[A-Za-z0-9_-]{8,128})")
POLITICA = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://tile.openstreetmap.org; base-uri 'none'; object-src 'none'; form-action 'none'; frame-ancestors 'none'"
REDES_PRIVADAS = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
CAMPOS_PUBLICOS = ("fruta", "produtor", "origem", "selo_faixa_segura")


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


cliente = build_opener(ProxyHandler({}), SemRedirecionamento())


class PaginaPublica(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass

    def responder(self, status, tipo, corpo):
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", POLITICA)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        if IPv4Address(self.client_address[0]) not in self.server.subrede:
            self.responder(403, "text/plain", b"Disponivel somente na rede local.")
            return

        caminho = self.path.partition("?")[0]
        if caminho in ARQUIVOS:
            arquivo, tipo = ARQUIVOS[caminho]
            self.responder(200, tipo, (FRONT / arquivo).read_bytes())
        elif CODIGO.fullmatch(caminho):
            consulta = ''
            if caminho.startswith('/api/v1/publico/') and '?' in self.path:
                try:
                    parametros = parse_qs(self.path.partition('?')[2], strict_parsing=True)
                    limites = {'offset': (0, 2147483647), 'limit': (1, 500),
                               'route_offset': (0, 2147483647), 'route_limit': (1, 500)}
                    for nome, valores in parametros.items():
                        if nome not in limites or len(valores) != 1 or not valores[0].isascii() or not valores[0].isdecimal():
                            raise ValueError('Consulta inválida')
                        minimo, maximo = limites[nome]
                        if not minimo <= int(valores[0]) <= maximo:
                            raise ValueError('Consulta inválida')
                    consulta = '?' + urlencode({nome: valores[0] for nome, valores in parametros.items()})
                except ValueError:
                    self.responder(422, 'application/json', b'{"erro":"Consulta invalida."}')
                    return
            try:
                with cliente.open(API + caminho + consulta, timeout=5) as resposta:
                    corpo = resposta.read(2_097_153)
                if len(corpo) > 2_097_152:
                    self.responder(502, "application/json", b'{"erro":"Resposta indisponivel."}')
                    return
                registro = json.loads(corpo)
                if not isinstance(registro, dict):
                    raise ValueError('Documento indisponível')
                if caminho.startswith("/api/v1/laudos/"):
                    publico = registro
                elif caminho.startswith("/api/v1/publico/"):
                    publico = documento_publico(registro)
                else:
                    publico = {campo: registro[campo] for campo in CAMPOS_PUBLICOS}
                self.responder(200, "application/json; charset=utf-8", json.dumps(publico).encode())
            except HTTPError as erro:
                if erro.code == 404:
                    self.responder(404, "application/json", b'{"erro":"Lote nao encontrado."}')
                else:
                    self.responder(502, "application/json", b'{"erro":"API indisponivel."}')
            except (URLError, TimeoutError, ValueError, KeyError, TypeError):
                self.responder(502, "application/json", b'{"erro":"API indisponivel."}')
        else:
            self.responder(404, "text/plain", b"Pagina nao encontrada.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Uso: python tools/servir_qr_local.py 192.168.1.20/24")
    interface = IPv4Interface(sys.argv[1])
    if not any(interface.network.subnet_of(rede) for rede in REDES_PRIVADAS):
        raise SystemExit("Informe um IPv4 privado da interface local com o prefixo da rede.")
    with ThreadingHTTPServer((str(interface.ip), 5501), PaginaPublica) as servidor:
        servidor.subrede = interface.network
        print(f"Página pública disponível em http://{interface.ip}:5501", flush=True)
        servidor.serve_forever()
