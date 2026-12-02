"""Prepara certificados locais sem instalar confiança no computador ou celular."""

import argparse
import ipaddress
from pathlib import Path
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip", required=True, type=ipaddress.IPv4Address)
    parser.add_argument("--renovar-servidor", action="store_true")
    args = parser.parse_args()
    if not args.ip.is_private or args.ip.is_unspecified or args.ip.is_multicast or args.ip.is_reserved:
        parser.error("Utilize o IPv4 privado do computador na rede local.")
    openssl = shutil.which("openssl")
    if not openssl:
        instalado = Path("C:/Program Files/Git/usr/bin/openssl.exe")
        if instalado.is_file():
            openssl = str(instalado)
    if not openssl:
        parser.error("OpenSSL não encontrado. Instale-o ou disponibilize-o no PATH.")

    raiz = Path(__file__).resolve().parents[1]
    pasta = raiz / ".coordenacao" / "tls-local"
    if not pasta.resolve().is_relative_to(raiz):
        parser.error("A pasta de certificados precisa permanecer dentro do projeto.")
    pasta.mkdir(parents=True, exist_ok=True)
    configuracao = pasta / "openssl-local.cnf"
    configuracao.write_text("[req]\nprompt=no\ndistinguished_name=dn\n[dn]\nCN=PlantSync Local\n", encoding="ascii")

    def executar(*argumentos):
        resultado = subprocess.run([openssl, *argumentos], cwd=pasta, capture_output=True, text=True)
        if resultado.returncode:
            parser.error("OpenSSL recusou a operação: " + resultado.stderr.strip())

    ca = pasta / "ca-plantsync.crt"
    chave_ca = pasta / "ca-plantsync.key"
    if ca.exists() != chave_ca.exists():
        parser.error("A autoridade local está incompleta. Recupere o par original antes de continuar.")
    if not ca.exists() and ((pasta / "servidor.crt").exists() or (pasta / "servidor.key").exists()):
        parser.error("Recupere a autoridade original antes de renovar um servidor existente.")
    if not ca.exists():
        executar("req", "-config", configuracao.name, "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365",
                 "-keyout", chave_ca.name, "-out", ca.name, "-subj", "/CN=PlantSync Local CA",
                 "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                 "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    publico_celular = pasta / "ca-plantsync.cer"
    executar("x509", "-in", ca.name, "-outform", "DER", "-out", publico_celular.name)

    cert = pasta / "servidor.crt"
    chave = pasta / "servidor.key"
    if (cert.exists() or chave.exists()) and not args.renovar_servidor:
        parser.error("Certificado do servidor já existe. Para trocar IP ou renovar, use --renovar-servidor.")
    extensoes = pasta / "servidor.ext"
    extensoes.write_text(
        "basicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"subjectAltName=DNS:localhost,IP:127.0.0.1,IP:{args.ip}\n", encoding="ascii")
    executar("req", "-config", configuracao.name, "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", chave.name,
             "-out", "servidor.csr", "-subj", "/CN=PlantSync Local")
    executar("x509", "-req", "-in", "servidor.csr", "-CA", ca.name, "-CAkey", chave_ca.name,
             "-CAcreateserial", "-out", cert.name, "-days", "30", "-sha256", "-extfile", extensoes.name)
    executar("verify", "-CAfile", ca.name, cert.name)
    print(f"HTTPS preparado para https://{args.ip}:8443")
    print(f"Certificado público para confiar no celular: {publico_celular}")
    print("Nenhum certificado foi instalado no sistema. Chaves permanecem na pasta local.")


if __name__ == "__main__":
    main()
