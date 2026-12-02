# Rastrear uma viagem pelo celular

O ESP mede temperatura e umidade. A localização vem do celular ou de uma integração autorizada da transportadora.

## Usar o painel

1. Abra o PlantSync por **HTTPS**, com certificado aceito no aparelho, e entre na empresa responsável. Sua conta precisa de permissão para operar a viagem.
2. Cadastre a viagem e vincule os lotes ao compartimento correspondente.
3. Em **Viagens**, abra a viagem e toque em **Iniciar rastreio no celular**. Permita o acesso à localização.
4. Aguarde a confirmação de envio. Confira ponto, horário e a opção **Ver posições em tabela**. **Atualizar mapa e posições** consulta os dados novamente.
5. Mantenha a página aberta durante a coleta. Ao terminar, toque em **Encerrar rastreio**.

Tela bloqueada e execução em segundo plano podem suspender a coleta. Um endereço HTTP por IP pode abrir o painel e o mapa, mas não habilita a geolocalização no celular. A API de localização exige contexto seguro e permissão do aparelho. [Especificação W3C](https://www.w3.org/TR/geolocation/).

## Se a rede ou o mapa falhar

Cada tentativa de enviar posição tem prazo de 15 segundos. Se falhar, a tela informa a pendência e oferece **Tentar enviar posição**. O retorno da conexão também tenta reenviar. A mesma posição mantém seu identificador, evitando duplicação quando o servidor recebeu os dados, mas a resposta se perdeu.

Somente a última posição pendente fica na memória desta página: isso não recupera um percurso inteiro sem conexão. Fechar a página, sair da conta ou encerrar a coleta descarta a pendência.

Sem a biblioteca do mapa ou a cartografia externa, consulte a mensagem e a tabela de posições. Use **Atualizar mapa e posições** para tentar carregar novamente. Nenhum percurso é inventado para preencher a ausência de GPS.

## Preparar HTTPS na rede local

Primeiro, conclua a instalação normal do projeto e seu `.env`, conforme o [README](../README.md). Notebook e celular precisam estar numa rede que permita acesso entre eles. Os comandos abaixo partem da raiz do repositório. É necessário OpenSSL; no Windows, a ferramenta também reconhece a instalação padrão do Git.

Descubra o IPv4 Wi-Fi do computador: `ipconfig` no Windows ou `ip -4 addr` no Linux. Substitua o IP de exemplo pelo endereço do seu computador.

**Windows — PowerShell:**

```powershell
& '.\back_end\.venv\Scripts\python.exe' tools/preparar_https_local.py --ip 192.168.1.20
```

**Linux:**

```bash
./back_end/.venv/bin/python tools/preparar_https_local.py --ip 192.168.1.20
```

Os certificados ficam em `.coordenacao/tls-local/`, ignorada pelo Git. Transfira para o aparelho **somente `ca-plantsync.cer`**, o certificado público. Os arquivos `.key` permanecem no computador.

No iPhone, instale o perfil desse certificado e habilite a confiança SSL/TLS em **Ajustes → Geral → Sobre → opções de confiança dos certificados**, para **PlantSync Local CA**. Instalar o perfil não ativa essa confiança automaticamente. [Instruções oficiais da Apple](https://support.apple.com/en-us/102390). No Android, use as opções de instalação de certificado de autoridade do aparelho; os menus variam por fabricante.

Pare outras instâncias locais da API e execute:

```powershell
# Windows — inicia API e painel juntos
& '.\back_end\.venv\Scripts\python.exe' tools/servir_https_local.py --host 0.0.0.0 --cert .coordenacao/tls-local/servidor.crt --key .coordenacao/tls-local/servidor.key
```

```bash
# Linux
./back_end/.venv/bin/python tools/servir_https_local.py --host 0.0.0.0 --cert .coordenacao/tls-local/servidor.crt --key .coordenacao/tls-local/servidor.key
```

Abra no celular `https://IP-DO-COMPUTADOR:8443`. A porta TCP 8443 precisa estar acessível na rede local. Não é necessário publicar essa porta no roteador. Sem `--host`, o servidor atende apenas o próprio computador.

Se o IP mudar ou o certificado do servidor vencer, repita a preparação com o novo IP e `--renovar-servidor`, depois reinicie o servidor. Essa renovação conserva a autoridade local já confiada no aparelho. As ferramentas não instalam certificados no sistema automaticamente.

## Conferir o GPS real

Com a origem HTTPS confiável, inicie a coleta e confira duas posições com horários diferentes. Caminhe alguns metros e confirme a mudança na tabela e no mapa. Depois confira encerramento e uma interrupção de rede. Não substitua esse teste físico pelas posições controladas dos testes automatizados.
