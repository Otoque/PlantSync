# Corrigir cadastros e acompanhar o lote

O painel oferece **Editar**, **Arquivar** e **Histórico** nos cadastros operacionais. Arquivar retira o cadastro das listas ativas e preserva sua identidade, medições e registros anteriores. Use essa ação para retirar uma informação criada por engano sem apagar a rastreabilidade.

## Corrigir ou refazer

- **Ambientes:** edite o nome. Um ambiente com histórico não muda silenciosamente de câmara para compartimento. Para refazer, mova ou arquive os lotes presentes e desvincule os sensores antes de arquivar o ambiente.
- **Sensores:** edite o nome ou use **Mover vínculo** para mudar sua instalação. **Desvincular** encerra a instalação; não exclui o sensor nem libera seu canal. Para refazer o cadastro, arquive o sensor e crie outro. A troca de canal exige outra identidade para não misturar números de entrada de fontes diferentes.
- **Lotes e viagens:** edite os dados disponíveis ou arquive o cadastro, respeitando as operações em andamento. Os códigos `PS-` e `V-` permanecem reservados, porque identificam registros históricos. Para refazer, gere outro código; o código público antigo não identifica o novo lote.
- **Frutas:** edite nome, referência e faixas com justificativa. Os lotes existentes mantêm a faixa copiada em sua criação. Arquivar uma fruta a retira das opções para novos lotes e preserva os anteriores.
- **Empresas e equipe:** use edição, desativação e revogação de acesso. Essas ações preservam os registros e obedecem às restrições administrativas. O histórico de acessos está nas configurações da equipe.

As correções e os arquivamentos registram pessoa, empresa, motivo, horários e valores anteriores e posteriores. A versão evita salvar por cima de uma alteração recente de outro operador. Após arquivar, use **Histórico de arquivados** para localizar o registro por nome e identificador. Não é preciso manter o cadastro ativo para consultar sua auditoria.

## Avançar e retornar fases

No detalhe do lote, as ações disponíveis aparecem no cabeçalho. **Retornar fase** exige justificativa e preserva o avanço anterior no histórico. Sua disponibilidade depende do papel, da política e da fase atual. A preparação é a primeira fase e não possui uma etapa anterior.

O retorno para carregamento ou trânsito exige que a viagem e o ambiente de destino ainda estejam ativos. Se um deles foi arquivado após o recebimento, o sistema recusa o retorno e mantém a fase, os horários e o histórico anteriores.

Carregamento, despacho e recebimento são registros diferentes. Uma correção não deve apagar um evento físico ou atribuir leituras a um período em que o lote não estava no ambiente informado.

## Entender uma medição ausente

O vínculo é **fonte do sensor → instalação em ambiente → permanência do lote nesse ambiente**. As associações usam início inclusivo e fim exclusivo.

Se a carga sai da câmara para o compartimento, o sensor que continua na câmara não passa a medir o caminhão. Com uma única placa acompanhando a carga, registre sua mudança de instalação no horário efetivo. Para medir os dois ambientes simultaneamente, são necessárias fontes distintas.

O detalhe apresenta o diagnóstico e a ação **Atualizar medições · ThingSpeak**. Sem leitura, ele distingue a ausência de sensor, a espera pela primeira medição e a existência de dados fora do período do lote. Uma leitura antiga continua no histórico, com horário e indicação de desatualização. Ela não vira temperatura atual por ter sido sincronizada agora.

O estado de atualização usa uma referência técnica de cinco minutos. Esse indicador não substitui a política de alerta de ausência configurada pela empresa, nem valida conservação. O selo permanece pendente até a aprovação dos critérios próprios.

## Sincronização automática

Ao iniciar a API, o servidor importa cada fonte ThingSpeak ativa de empresa ativa, com canal válido. O primeiro ciclo começa na inicialização; os seguintes aguardam `PLANTSYNC_THINGSPEAK_SYNC_INTERVALO` segundos após o fim do ciclo anterior (padrão: `60`). Configure `PLANTSYNC_THINGSPEAK_SYNC_INTERVALO=0` para desativar. O ambiente aceita `0` ou valores de `15` a `3600` segundos; valores fora dessa faixa ou inválidos usam `60`. A sincronização manual continua disponível para quem tem permissão.

Não há sobreposição de ciclos no mesmo processo. **Em implantação com vários processos/workers, habilite o importador em apenas um deles** e configure `0` nos demais. O desligamento espera a conclusão segura da chamada externa em andamento, cancela antes da próxima página/fonte e fecha a sessão. O transporte existente usa timeout de 15 segundos de inatividade na conexão/leitura, sem prazo total para a resposta; uma resposta que continua enviando dados pode durar mais. Fontes com histórico muito extenso também podem alongar o ciclo. As ocorrências são analisadas uma vez por empresa após importar todas as suas fontes, em transação separada: falha de análise não desfaz medições já importadas nem impede outras empresas. Novas amostras não alteram a versão do cadastro do sensor e não invalidam formulários de edição. A deduplicação usa fonte e `entry_id`; horários originais e permanências permanecem preservados. Fontes arquivadas, empresas inativas ou fontes alteradas durante a consulta são revalidadas antes da gravação.

O detalhe do lote e a página de ambientes/sensores consultam dados a cada 15 segundos, sem executar sincronização pelo navegador. Cada tentativa também atualiza o contexto de acesso; alterações de permissões são refletidas mesmo quando os dados continuam consultáveis. A consulta pausa quando a aba está oculta ou um diálogo está aberto. Falhas temporárias mantêm os dados visíveis e informam a tentativa de atualização; perda de acesso encerra a visualização. Foco, rolagem, aba, filtros, recorte do gráfico e posição/zoom do mapa são preservados nas atualizações.

A placa precisa continuar enviando ao mesmo canal cadastrado. Em canais privados, configure a chave de leitura no ambiente do servidor com o nome `PLANTSYNC_THINGSPEAK_CHAVE_<empresa_id>_<canal>`, sem incluí-la no código. Se o ThingSpeak não receber novas entradas, a sincronização mantém a última medição e seu horário; ela não gera dados, não corrige o hardware e não aprova o selo de conservação.

## Mapa e QR

O detalhe do lote mostra o mapa da viagem quando há acesso à rota. Sem posições registradas, a tela apresenta a base cartográfica como referência e informa a ausência de GPS. Não desenha um percurso simulado. Abra a viagem para iniciar uma fonte de localização autorizada. A placa com DHT11 não fornece posição GPS automaticamente.

O QR público mostra identificação, fase, última temperatura, umidade, faixa, horário, estado do acompanhamento, análise de conservação, gráfico e leituras sem outro link ou login. As páginas do gráfico e da tabela informam seu recorte e permitem navegar pelo histórico. Avaliação pendente não significa carga liberada.

A rota pública aparece após a conclusão das viagens envolvidas, quando todos os participantes atuais e históricos foram recebidos. Cada QR mostra somente o trecho de transporte do próprio lote. Retornar uma fase volta a bloquear a rota nas novas consultas. Dados de clientes, responsáveis, veículos e registros internos continuam restritos. O laudo autenticado e seus links de revisão permanecem disponíveis separadamente.

Ao trocar a rede do computador, confira `front_end/qr-publico.local.json` e o servidor `tools/servir_qr_local.py`. Etiquetas já impressas conservam o endereço anterior. O proxy público não publica as rotas de login ou de gestão; o painel operacional precisa de endereço próprio acessível e autenticação.

## Contrato resumido

| Operação | API v1 |
|---|---|
| Corrigir ambiente ou sensor | `PATCH /ambientes/{id}`, `PATCH /sensores/{id}` |
| Corrigir viagem | `PATCH /viagens/{codigo}` |
| Arquivar cadastro | `POST /ambientes/{id}/arquivar`, `/sensores/{id}/arquivar`, `/lotes/{codigo}/arquivar`, `/viagens/{codigo}/arquivar`, `/frutas/{id}/arquivar` |
| Consultar arquivados | `GET /cadastros/{tipo}?archived=true` |
| Consultar auditoria | `GET /cadastros/{tipo}/{id}/historico` |

Tipos de cadastro: `ambiente`, `sensor`, `lote`, `viagem` e `fruta`. Edições e arquivamentos operacionais usam `version` e `reason`. A gestão é restrita ao titular autorizado da empresa. O compartilhamento de um lote não concede administração dos cadastros de origem. Vínculos aceitam motivo e versão; chamadas antigas sem esses campos mantêm compatibilidade e recebem motivo técnico identificado na auditoria.
