"""Serve a API e o painel na mesma origem HTTPS de desenvolvimento."""

import argparse
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cert", type=Path, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8443)
    args = parser.parse_args()
    if not args.cert.is_file() or not args.key.is_file():
        parser.error("Informe os arquivos existentes de certificado e chave privada.")
    if not 1 <= args.port <= 65535:
        parser.error("A porta deve estar entre 1 e 65535.")

    raiz = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(raiz / "back_end"))
    from app import app
    from fastapi.staticfiles import StaticFiles
    import uvicorn

    app.mount("/", StaticFiles(directory=raiz / "front_end", html=True), name="painel-local-https")
    uvicorn.run(app, host=args.host, port=args.port,
                ssl_certfile=str(args.cert.resolve()), ssl_keyfile=str(args.key.resolve()))


if __name__ == "__main__":
    main()
