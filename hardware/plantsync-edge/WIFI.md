# Redes Wi-Fi pré-cadastradas

O modo multirrede usa `WiFiMulti`, incluído no core ESP32. Cadastre somente redes
que você pode usar. Nenhuma biblioteca nova é necessária para esta mudança.

## Configuração local

Copie `credentials.h.example` para `credentials.h` na pasta do sketch e preencha
localmente. Nunca versione esse arquivo nem compartilhe senhas em logs.

Sem `PLANTSYNC_WIFI_MULTIRREDE`, o firmware usa diretamente
`WiFi.begin(WIFI_SSID, WIFI_PASSWORD)`, preservando a configuração antiga,
inclusive a busca da rede oculta e os limites próprios do core (SSID até 32 bytes
e senha até 64 bytes, incluindo PSK hexadecimal de 64 caracteres).

Para várias redes, descomente `PLANTSYNC_WIFI_MULTIRREDE` no arquivo local e
preencha `REDES_WIFI`. A estrutura `RedeWiFi` contém `const char* ssid` e
`const char* senha`. Apenas essa lista é usada com a macro ativa. Para conservar
a rede antiga, mantenha `{WIFI_SSID, WIFI_PASSWORD}` na lista.

O cadastro WiFiMulti do core 3.3.12 aceita SSID de até **31 bytes** e senha de até
**63 bytes**. Portanto, a lista não aceita SSID de 32 bytes nem PSK hexadecimal
de 64 caracteres. Essas entradas recebem diagnóstico e são ignoradas; nesse
caso, use a configuração antiga para essa rede. Entradas com SSID vazio também
são ignoradas. Se nenhuma rede puder ser cadastrada, há diagnóstico e nenhuma
varredura. Falha transitória no cadastro é repetida na próxima tentativa, sem
cadastrar novamente as entradas já aceitas.

Senha vazia permite uma rede aberta explicitamente cadastrada. Redes abertas
fora da lista não são incluídas. A autenticação da AP conectada também é
verificada: uma entrada com senha preenchida nunca aceita `WIFI_AUTH_OPEN`,
mesmo quando uma rede aberta anuncia o mesmo SSID. Isso não autentica a identidade
do roteador nem substitui uma rede segura.

Alterações na configuração exigem recompilar e gravar o firmware. Não há
configuração por celular nesta versão.

## Compilar no Arduino IDE

Este procedimento usa somente os arquivos de `hardware/plantsync-edge`, sem
configuração privada do clone:

1. Crie uma pasta de trabalho chamada `PlantSync-Edge` fora do versionamento.
   Copie `main.ino` para ela e renomeie a cópia para `PlantSync-Edge.ino`.
2. Copie `credentials.h.example` para essa mesma pasta, renomeando para
   `credentials.h`. Para verificar a compilação, use valores fictícios.
3. Abra `PlantSync-Edge.ino` no Arduino IDE. Use o pacote **esp32 by Espressif
   Systems 3.3.12** e instale as bibliotecas de `libraries.txt`. **PubSubClient**
   só é necessária ao habilitar MQTT.
4. Em **Ferramentas → Placa → esp32**, selecione **ESP32C3 Dev Module**. O
   firmware mantém HTTP/ThingSpeak como padrão. Para habilitar MQTT, descomente
   `USAR_MQTT` em `main.ino`, configure `MQTT_CA_CERT` em `credentials.h` com a
   CA confiável do broker e instale PubSubClient. A compilação recusa MQTT sem
   esse certificado. Mantenha **Core Debug Level: None** para evitar logs
   internos de SSIDs. Clique em **Verificar** sem gravar a placa.
5. Verifique a configuração padrão, depois ative a macro multirrede e repita com
   duas redes fictícias e uma entrada vazia. Se for validar MQTT, faça isso
   apenas com uma CA de broker válida e sem incluir credenciais no repositório.
   Guarde a saída de compilação de cada configuração.

Alternativa pelo Arduino CLI, quando o core e as bibliotecas já estão disponíveis
nos diretórios padrão (o nome da pasta e do `.ino` deve coincidir):

```powershell
arduino-cli compile --fqbn esp32:esp32:esp32c3 'CAMINHO/PlantSync-Edge'
```

A placa física ESP32 clássica exige **ESP32 Dev Module** (`esp32:esp32:esp32`)
e a cópia preparada para seus pinos. Compilar esta fonte para C3 não comprova
execução no ESP32 clássico. Grave somente após conferir placa e porta, sem
apagar toda a flash.

## Funcionamento e limites

Enquanto conectado, o firmware não inicia nova varredura. A perda de conexão
libera a seleção de uma rede conhecida disponível. Entre candidatas, WiFiMulti
escolhe pelo resultado da busca, sem prioridade pela ordem da lista.

O intervalo de retentativa é próprio: 20 segundos contados após o término da
tentativa anterior. O temporizador de envio permanece separado e a reconexão
automática do core fica desativada. Falha ou timeout cancela a associação pendente,
impedindo que ela termine mais tarde sem passar pela validação de autenticação.

O modo multirrede procura primeiro redes visíveis. Somente se essa tentativa
não conectar, cancela a associação pendente e faz uma segunda busca incluindo
redes ocultas. Assim, uma conexão visível bem-sucedida evita o custo de sondar
redes ocultas.

As duas tentativas bloqueiam o loop durante suas varreduras síncronas finitas e
associações. Cada espera de associação tem limite de 5 segundos; isso **não**
limita a duração total das buscas. O limite de varredura do core é finito em cada
chamada. A segunda busca pode tentar várias combinações de AP e credenciais,
acrescentando cerca de 1 segundo interno por sondagem além do tempo de associação.
A quantidade de candidatas aumenta a espera; se a busca visível falhar, os tempos
das duas buscas se somam antes do intervalo de retentativa de 20 segundos.

Os intervalos de leitura e envio permanecem configurados, mas **leituras, envios e
atualização do LED podem atrasar** enquanto a conexão bloqueia o loop. A rede
conectada sem internet não provoca troca automática; portais de login também não
são resolvidos.

## Testes físicos — pendentes até execução pelo coordenador

1. Preencha localmente duas redes reais autorizadas, compile e grave na placa
   identificada. Mantenha canal, sensores e transporte existentes.
2. Disponibilize só a primeira rede; confirme conexão e envio. Disponibilize a
   segunda mantendo a primeira: a placa deve conservar o enlace atual.
3. Desligue a primeira; aguarde desconexão, intervalo e seleção da segunda.
   Confirme pelo diagnóstico `[WI-FI ] Rede cadastrada #2 conectada.` e por um
   novo envio, não apenas pelo RSSI. O número é a posição na lista (iniciada em
   1), sem revelar SSID ou senha; na configuração antiga será sempre #1.
4. Desligue ambas: confira tentativas espaçadas e leituras/LED entre tentativas.
   Religue uma rede e observe recuperação.
5. Em configuração de ensaio, use senha errada para a candidata mais forte e
   senha correta para outra. Confirme rejeição da primeira, tentativas finitas e
   posterior seleção da outra; uma única tentativa não garante testar todas.
6. Teste uma rede oculta com credencial correta, primeiro no modo antigo e depois
   na lista multirrede dentro dos limites 31/63. Confirme associação e envio.
7. Teste uma rede aberta com SSID explicitamente cadastrado e senha vazia: ela
   deve conectar. Outra rede aberta fora da lista deve ser ignorada.
8. Em ambiente de ensaio isolado, disponibilize uma rede aberta com o mesmo SSID
   de uma entrada cuja senha está preenchida. Ela deve ser rejeitada. Remova essa
   rede e confirme recuperação da conexão protegida autorizada.
9. Registre horários/resultados sem expor senhas, chaves ou identificadores
   privados. Compilação bem-sucedida não substitui esses testes.
