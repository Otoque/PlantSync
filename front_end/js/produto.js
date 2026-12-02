import {rememberFocus, restoreFocus, startRefresh} from './produto-atualizacao.js';
import {api, key, list, lotPath, post, publicConfig, publicUrl, session, setSession, tripPath} from './produto-api.js';
import {drawMap, drawReadings, readingsTable} from './produto-monitor.js';
import {openAction, settingsView} from './produto-formularios.js';
import {date, empty, esc, number, setTimezone, table} from './produto-texto.js';
import {activeTracking, closeTracking, dropTracking, retryPosition, startTracking} from './produto-rastreio.js';
import {icon} from './produto-icones.js';
import {overviewMarkup,startOverview} from './produto-painel.js';
import {parsePanelFilters} from './produto-filtros-painel.js';

export {date, empty, esc, number, table} from './produto-texto.js';

const app = document.getElementById('app');
const modal = document.getElementById('dialog');
const toastElement = document.getElementById('toast');
const viewLoading = document.getElementById('view-loading');
const phases = ['Preparação', 'Aguardando despacho', 'Em trânsito', 'Recebido'];
const roleNames = {gestor:'Gestor de operações', administrador:'Administrador da empresa', cliente:'Cliente'};
const nav = [
  ['inicio','◫','Visão geral','consultar'], ['lotes','▤','Lotes','consultar'], ['viagens','↗','Viagens','consultar'],
  ['ambientes','▧','Ambientes e sensores','operar'], ['alertas','◷','Alertas','consultar'], ['etiquetas','▦','Etiquetas QR','etiquetas'],
  ['configuracoes','⚙','Configurações']
];
const brand = '<span class="brand-mark" aria-hidden="true"></span>PlantSync';
const selected = new Set();
const configPromise = publicConfig();
let context;
let resources = {};
let cleanupView;
let detailMapViewport;
let currentMapViewport;
let request;
let toastTimer;
let loginNotice = '';
let pendingMfaToken = '';
let search = '';
let phaseFilter = '';
const lotPageSize = 100;
let lotOffset = 0;
let lotRequest;
let lotSearchTimer;
let listMode = false;
let detailTab = 'visao';
let preferences = 'perfil';
let readingsOffset = null;
let historyOffset = 0;
let currentProfile;
let modalOpener;
let lotFilters = {};
let lotFilterError = '';
let lastLotQuery = '';
let navigationOpen = false;
let previousOverflow = '';
const mobileNavigation = matchMedia('(max-width:760px)');

export const tag = (value, color='') => `<span class="tag ${color}">${esc(value)}</span>`;
export const button = (label, action, id, style='') => `<button type="button" class="btn ${style}" data-action="${action}"${id == null ? '' : ` data-id="${esc(id)}"`}>${esc(label)}</button>`;
export const filterControl = label => `<label class="field full">${esc(label)}<input type="search" data-catalog-filter placeholder="Digite para filtrar"></label><p data-filter-empty hidden role="status">Nenhum cadastro corresponde ao filtro.</p><p class="muted">Cadastros arquivados ficam fora das listas ativas. O histórico é preservado.</p>${permitted('operar') ? `<div class="actions section-space">${button('Histórico de arquivados','lookup-audit')}</div>` : ''}`;
const maintenance = (kind,id) => button('Editar',`edit-${kind}`,id)+button('Arquivar',`archive-${kind}`,id,'danger')+button('Histórico',`audit-${kind}`,id);
export const info = (label, value) => `<div class="info-row"><span>${esc(label)}</span><span>${esc(value || '—')}</span></div>`;
const formatTemp = value => value == null ? '—' : `${number(value)} °C`;
const interval = lot => Array.isArray(lot.range) && lot.range.every(value => value != null) ? `${lot.range.map(number).join(' a ')} °C` : '—';
const outOfRange = lot => lot.temperature != null && interval(lot) !== '—' && (lot.temperature < lot.range[0] || lot.temperature > lot.range[1]);
const phase = value => phases[value] || '—';
const phaseTag = value => tag(phase(value), ['', 'orange', 'blue', 'green'][value]);
const initials = name => String(name || 'PlantSync').trim().split(/\s+/).slice(0, 2).map(part => part[0]).join('').toUpperCase();
const lotHref = lot => `#lote/${key(lot.id)}`;
const permitted = permission => list(context?.empresa?.permissoes).includes(permission);
const can = (lot, command) => list(lot?.permissions).includes(command);
const company = () => context?.empresa;
const profile = () => ({...session?.usuario,...context?.usuario,...currentProfile});

function heading(title, subtitle='', actions='') {
  return `<div class="heading"><div><h1>${esc(title)}</h1>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div>${actions ? `<div class="actions">${actions}</div>` : ''}</div>`;
}

export function panel(title, body, action='') {
  return `<section class="panel"><div class="panel-head"><h2>${esc(title)}</h2>${action}</div><div class="panel-body">${body}</div></section>`;
}

export function toast(message) {
  clearTimeout(toastTimer);
  toastElement.textContent = message;
  toastElement.hidden = false;
  toastTimer = setTimeout(() => { toastElement.hidden = true; }, 5500);
}

function route() {
  const [path,query=''] = location.hash.slice(1).split('?');
  const [screen, encoded, modifier] = path.split('/');
  try { return [screen || 'inicio', encoded ? decodeURIComponent(encoded) : '', modifier || '', query]; }
  catch { return ['inicio', '']; }
}

function navigate(path) {
  if (location.hash === `#${path}`) load({focus:'#conteudo'});
  else location.hash = path;
}

function setNavigation(open,restore=true) {
  const sidebar=app.querySelector('.sidebar');
  const wasOpen=navigationOpen;
  open=Boolean(open&&mobileNavigation.matches&&sidebar);
  if(open&&!wasOpen){previousOverflow=document.body.style.overflow;document.body.style.overflow='hidden';}
  if(!open&&wasOpen)document.body.style.overflow=previousOverflow;
  navigationOpen=open;
  if(!sidebar)return;
  sidebar.classList.toggle('is-open',open);
  sidebar.inert=mobileNavigation.matches&&!open;
  if(open){sidebar.setAttribute('role','dialog');sidebar.setAttribute('aria-modal','true');}
  else{sidebar.removeAttribute('role');sidebar.removeAttribute('aria-modal');}
  const workspace=app.querySelector('.workspace');if(workspace)workspace.inert=open;
  const toggle=app.querySelector('[data-action="nav-toggle"]');toggle?.setAttribute('aria-expanded',String(open));
  const scrim=app.querySelector('.nav-scrim');if(scrim)scrim.hidden=!open;
  if(open)sidebar.querySelector('[data-action="nav-close"]')?.focus();
  else if(wasOpen&&restore)toggle?.focus({preventScroll:true});
}

function readLotQuery(query) {
  if(query!==lastLotQuery)lotOffset=0;
  lastLotQuery=query;
  const params=new URLSearchParams(query);
  search=params.get('busca') || '';
  const invalidSearch=params.getAll('busca').length>1 || search.length>240;
  params.delete('busca');
  const parsed=parsePanelFilters(params.toString());
  lotFilters=parsed.query || {};
  lotFilterError=invalidSearch?'Confira a busca no endereço. Limpe os filtros para recomeçar.':parsed.error || '';
  phaseFilter=lotFilters.fase==null?'':String(lotFilters.fase);
}

function writeLotQuery() {
  const params=new URLSearchParams();
  for(const [name,value] of Object.entries(lotFilters))params.set(name,String(value));
  if(search.trim())params.set('busca',search.trim());
  lastLotQuery=params.toString();
  window.history.replaceState(null,'',`#lotes${lastLotQuery?'?'+lastLotQuery:''}`);
}

function showTracking() {
  const target = document.getElementById('tracking-banner');
  if (!target) return;
  const tracking = activeTracking;
  if (!tracking) { target.replaceChildren(); return; }
  const pending = tracking.pendingPosition && !tracking.sending;
  target.innerHTML = `<div class="notice tracking-banner"><div role="status"><strong>Rastreio por celular · ${esc(tracking.id)}</strong><br>${esc(tracking.status)}${tracking.lastSent ? ` Último envio em ${date(tracking.lastSent)}.` : ''}${pending ? '<p>Apenas a última posição é mantida enquanto esta página estiver aberta.</p>' : ''}</div><div class="actions">${pending ? button('Tentar enviar posição','retry-position',tracking.id) : ''}${button('Encerrar rastreio','stop-tracking',tracking.id)}</div></div>`;
}

function commit(content) {
  setNavigation(false,false);
  cleanupView?.();
  cleanupView = undefined;
  app.innerHTML = content;
}

function shell(content, active, title) {
  const person = profile();
  const enterprise = company();
  const accountLinks = person?.plataforma ? [['empresas','▣','Empresas']] : [];
  const links = enterprise ? [...nav, ...accountLinks] : [...accountLinks, ['configuracoes', '⚙', 'Configurações']];
  const visible = links.filter(([, , , permission]) => !permission || permitted(permission));
  const companyLabel = enterprise?.nome || 'Selecionar empresa';
  const hasCompanyChoice = list(session?.empresas).length > 0;
  const activeName = roleNames[enterprise?.papel] || (person?.plataforma ? 'Administrador da plataforma' : 'Minha conta');
  modal.classList.add('v6-dialog');
  commit(`<div class="layout v6"><button type="button" class="nav-scrim" data-action="nav-close" aria-label="Fechar navegação" tabindex="-1" hidden></button><aside class="sidebar" id="plantsync-sidebar" aria-label="Menu do PlantSync"><button type="button" class="sidebar-close" data-action="nav-close" aria-label="Fechar navegação">${icon('fechar')}</button><a class="brand" href="#inicio">${brand}</a>
    ${hasCompanyChoice ? `<button type="button" class="company" data-action="company"><span class="avatar">${esc(initials(companyLabel))}</span><span><strong>${esc(companyLabel)}</strong><br><small>${esc(activeName)}</small></span><span class="company-down" aria-hidden="true">⌄</span></button>` : ''}
    <div><span class="nav-label">Operação</span><nav class="nav-group" aria-label="Painel">${visible.map(([path,,label]) => `<a class="nav-link ${active === path ? 'active' : ''}" href="#${path}" ${active === path ? 'aria-current="page"' : ''}><span class="nav-icon" aria-hidden="true">${icon(path)}</span>${esc(label)}</a>`).join('')}</nav></div>
    <div class="sidebar-bottom"><div class="user"><span class="avatar" aria-hidden="true">${esc(initials(person?.nome))}</span><span><strong>${esc(person?.nome)}</strong><small>${esc(activeName)}</small></span>${button('Sair','logout',null,'text')}</div></div>
    </aside><div class="workspace"><header class="topbar"><div class="breadcrumb"><button type="button" class="nav-toggle" data-action="nav-toggle" aria-label="Abrir navegação" aria-expanded="false" aria-controls="plantsync-sidebar">${icon('menu')}</button><span class="breadcrumb-brand">PlantSync</span><span class="breadcrumb-separator">/</span> ${esc(title)}</div><div class="topbar-right"><span class="company-name">${esc(enterprise?.nome || '')}</span><span class="avatar" aria-label="${esc(person?.nome)}">${esc(initials(person?.nome))}</span></div></header><main class="main" id="conteudo" tabindex="-1"><div id="tracking-banner"></div>${content}</main></div></div>`);
  setNavigation(false,false);
  showTracking();
}

function login() {
  modal.classList.remove('v6-dialog');
  const redirect = route()[0] === 'aceitar-convite';
  const verification = Boolean(pendingMfaToken);
  commit(`<main class="login-page" id="conteudo" tabindex="-1"><section class="login-story"><a href="#login" class="brand">${brand}</a><div><h1>Cuidado em cada etapa da carga.</h1><p>Da câmara fria à entrega, acompanhe as condições e as pessoas responsáveis pelo caminho.</p><div class="login-illustration"><strong>Da origem ao destino</strong><div class="login-line"></div><div class="actions login-stages"><small>Preparação</small><span>→</span><small>Transporte</small><span>→</span><small>Entrega</small></div></div></div><small>Rastreabilidade para quem produz, transporta e recebe.</small></section><section class="login-side"><form class="login-form" data-form="login"><h2>${verification ? 'Confirme sua identidade.' : 'Bem-vindo de volta.'}</h2><p class="muted">${verification ? 'Informe o código do aplicativo autenticador ou um código de recuperação.' : 'Entre para acompanhar sua operação.'}</p>${verification ? `<input type="hidden" name="mfa_token" value="${esc(pendingMfaToken)}"><label class="field">Código de verificação<input name="otp_code" inputmode="numeric" autocomplete="one-time-code" maxlength="10"></label><label class="field">Código de recuperação (opcional)<input name="recovery_code" autocomplete="off" maxlength="32"></label><button type="submit" class="btn primary">Verificar →</button><button type="button" class="btn text" data-action="cancel-mfa">Voltar ao login</button>` : `<label class="field">Usuário ou e-mail<input name="usuario" required autocomplete="username"></label><label class="field">Senha<input name="senha" type="password" required autocomplete="current-password"></label><button type="submit" class="btn primary">Entrar →</button>`}<p class="error-message" role="alert">${esc(loginNotice)}</p>${!verification ? (redirect ? button('Aceitar convite','accept-invite') : button('Tenho um convite','accept-invite',null,'text')) : ''}</form></section></main>`);
}

function metric(label, value, accent=false) {
  return `<div class="panel metric ${accent ? 'accent' : ''}"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`;
}

function lotName(lot) { return [lot.fruit, lot.variety].filter(Boolean).join(' · '); }
function lotTable(lots, selectable=false) {
  return table([...(selectable?['Selecionar']:[]), 'Lote','Destino e cliente','Fase','Última medição','Responsável'], lots.map(lot => `<tr>${selectable ? `<td><input type="checkbox" aria-label="Selecionar ${esc(lot.id)}" data-select="${esc(lot.id)}" ${selected.has(lot.id) ? 'checked' : ''}></td>` : ''}<td><a href="${lotHref(lot)}"><strong>${esc(lot.id)}</strong><small>${esc(lotName(lot))}</small></a></td><td>${esc(lot.destination || '—')}<small>${esc(lot.client)}</small></td><td>${phaseTag(lot.phase)}${lot.pending ? '<small>Despacho a validar</small>' : ''}</td><td><span class="temperature ${outOfRange(lot) ? 'warn' : ''}">${formatTemp(lot.temperature)}</span><small>Faixa ${esc(interval(lot))}</small></td><td>${esc(lot.owner || '—')}<small>${esc(lot.trip || 'Sem viagem atribuída')}</small></td></tr>`), 'Nenhum lote para exibir.');
}

function lotCard(lot) {
  return `<a href="${lotHref(lot)}" class="lot-card"><div class="lot-card-head"><span class="lot-code">${esc(lot.id)}</span>${lot.boxes != null ? tag(`${number(lot.boxes)} caixas`) : ''}</div><h3>${esc(lotName(lot))}</h3><p class="owner">${esc(lot.client)}</p><p class="destination">${esc(lot.destination)}</p>${lot.pending ? `<p>${tag('Despacho a validar','orange')}</p>` : ''}<footer><span class="temperature ${outOfRange(lot) ? 'warn' : ''}">${formatTemp(lot.temperature)}</span><span>Faixa ${esc(interval(lot))}</span></footer>${lot.owner ? `<footer class="lot-owner"><span><span class="mini-avatar" aria-hidden="true">${esc(initials(lot.owner))}</span>${esc(lot.owner)}</span><span aria-hidden="true">↗</span></footer>` : ''}</a>`;
}

function lotBoard() {
  const lots = list(resources.lots).slice(0, lotPageSize);
  return listMode ? `<section class="panel">${lotTable(lots)}</section>` : `<div class="board">${phases.map((label, index) => {
    const group = lots.filter(lot => lot.phase === index);
    return `<section class="board-column"><div class="column-title"><span class="phase-dot ${['','loaded','transit','closed'][index]}"></span>${label}<span class="count">${group.length}</span></div>${group.map(lotCard).join('') || empty('Nenhum lote nesta fase')}</section>`;
  }).join('')}</div>`;
}

function lotListPath(offset = lotOffset) {
  const query = new URLSearchParams({limit:lotPageSize + 1,offset});
  if (search.trim()) query.set('busca',search.trim());
  for (const [name,value] of Object.entries(lotFilters)) query.set(name,String(value));
  return `/lotes?${query}`;
}

function lotPagination() {
  const length = list(resources.lots).length;
  if (lotOffset === 0 && length <= lotPageSize) return '';
  const range = length ? `${lotOffset + 1}–${lotOffset + Math.min(length,lotPageSize)}` : 'Nenhum lote nesta página';
  return `<div class="pagination">${lotOffset > 0 ? button('← Anterior','lot-page',-1) : ''}<small>${range}</small>${length > lotPageSize ? button('Próxima →','lot-page',1) : ''}</div>`;
}

function viewLots() {
  shell(heading('Cada lote, no seu caminho.', 'Acompanhe as etapas, as condições e quem está responsável.', permitted('operar') ? button('＋ Novo lote','new-lot',null,'primary')+button('Histórico de arquivados','lookup-audit') : '')
    + `<div class="toolbar"><div class="search"><input id="lot-search" maxlength="240" placeholder="Buscar lote, fruta ou cliente" aria-label="Buscar lotes" value="${esc(search)}"></div><select id="phase-filter" aria-label="Filtrar fase"><option value="">Todas as fases</option>${phases.map((label,index) => `<option value="${index}" ${phaseFilter === String(index) ? 'selected' : ''}>${label}</option>`).join('')}</select><div class="segmented mode"><button data-view="board" class="${listMode ? '' : 'active'}" aria-pressed="${!listMode}">Fluxo</button><button data-view="list" class="${listMode ? 'active' : ''}" aria-pressed="${listMode}">Lista</button></div></div>${Object.keys(lotFilters).length||lotFilterError?`<div class="notice"><p>${esc(lotFilterError || (lotFilters.recebido_desde?`Recebidos entre ${date(lotFilters.recebido_desde)} e ${date(lotFilters.recebido_ate)}, sem incluir o horário final.`:lotFilters.atencao?'Lotes com leitura fora da faixa ou despacho pendente.':lotFilters.desvio_atual?'Lotes com última leitura fora da faixa.':lotFilters.despacho_pendente?'Lotes com despacho a validar.':`Etapa: ${phase(lotFilters.fase)}.`))}</p><a class="btn" href="#lotes">Limpar filtros</a></div>`:''}<p id="lot-status" role="status"></p><div id="lot-results">${lotFilterError?empty('Corrija ou limpe os filtros para consultar os lotes.'):lotBoard()}</div><nav id="lot-pages" aria-label="Páginas de lotes">${lotFilterError?'':lotPagination()}</nav>`, 'lotes','Lotes');
}

async function refreshLots(offset, direction) {
  const results = document.getElementById('lot-results');
  if (!results || lotFilterError) return;
  request?.abort();
  lotRequest?.abort();
  lotRequest = new AbortController();
  const {signal} = lotRequest;
  const currentSession = session;
  const status = document.getElementById('lot-status');
  const pages = document.getElementById('lot-pages');
  const active = document.activeElement;
  const isCurrent = () => !signal.aborted && currentSession === session && results.isConnected;
  status.textContent = 'Carregando lotes…';
  results.setAttribute('aria-busy','true');
  try {
    const lots = await api(lotListPath(offset),{signal});
    if (!isCurrent()) return;
    lotOffset = offset;
    resources.lots = lots;
    results.innerHTML = lotBoard();
    pages.innerHTML = lotPagination();
    status.textContent = '';
    if (direction && active?.dataset.action === 'lot-page') {
      (pages.querySelector(`button[data-id="${direction}"]`) || pages.querySelector('button') || document.getElementById('lot-search'))?.focus();
    }
  } catch (error) {
    if (isCurrent()) status.textContent = error.message;
  } finally {
    if (isCurrent()) results.removeAttribute('aria-busy');
  }
}

function alertRow(alert) {
  const id = alert.lotId ?? alert.lote_id;
  const label = ({calor:'Temperatura acima da faixa',frio:'Temperatura abaixo da faixa',ausencia:'Ausência de medições',saida:'Saída detectada'})[alert.type] || 'Ocorrência de conservação';
  const description = alert.message || alert.mensagem || alert.descricao;
  return `<div class="stop"><div><strong>${esc(label)}</strong>${description ? `<small>${esc(description)}</small>` : ''}${alert.startedAt ? `<small>${date(alert.startedAt)}</small>` : ''}</div>${id ? `<a href="#lote/${key(id)}" class="btn">Ver lote ↗</a>` : ''}</div>`;
}

function viewOverview() {
  shell(overviewMarkup(permitted('operar')),'inicio','Visão geral');
  const currentSession=session;
  const enterprise=company()?.id;
  const currentRoute=location.hash;
  const root=app.querySelector('.overview-v6');
  cleanupView=startOverview(root,{isCurrent:()=>session===currentSession&&company()?.id===enterprise&&location.hash===currentRoute,onAccessError:error=>failure(error,'inicio'),renderLots:lotTable});
}
function flow(lot) {
  const current = [0,1,3,5][lot.phase];
  const times = [lot.preparedAt, lot.loadedAt, lot.departedAt, lot.departedAt, lot.receivedAt];
  return `<div class="panel flow">${['Preparação','Carregamento','Despacho','Em trânsito','Recebimento','Laudo'].map((label,index) => {
    const pending = index === 2 && lot.pending;
    const confirmed = Boolean(times[index]) && index < current && !pending;
    const unrecorded = index < current || (index === current && lot.legacy && index !== 5);
    const status = pending ? 'A validar' : times[index] ? date(times[index]) : unrecorded ? `Sem registro${lot.legacy ? ' (legado)' : ''}` : index === current && index !== 5 ? 'Em andamento' : '—';
    return `<div class="step ${confirmed ? 'done' : ''} ${index === current ? 'current' : ''} ${pending ? 'provisional' : ''}"><span class="step-circle" aria-hidden="true">${pending ? '!' : confirmed ? '✓' : index === current ? '•' : '○'}</span><strong>${label}</strong><small>${esc(status)}</small></div>`;
  }).join('')}</div>`;
}

const eventNames = {preparar:'Preparação registrada',preparado:'Preparação registrada',carregar:'Carregamento registrado',carregado:'Carregamento registrado',despachar:'Despacho confirmado',despachado:'Despacho confirmado',receber:'Recebimento registrado',recebido:'Recebimento registrado',retornar:'Retorno de fase',retornado:'Retorno de fase','validar-despacho':'Despacho validado',despacho_validado:'Despacho validado',saida_detectada:'Saída detectada'};

function history(events) {
  return list(events).length ? `<ol class="timeline">${events.map(event => `<li><time datetime="${esc(event.efetivo_em)}">${date(event.efetivo_em)}</time><strong>${esc(eventNames[event.tipo] || String(event.tipo || 'Movimentação').replaceAll('_',' '))}</strong><p>${esc([event.autor,event.empresa].filter(Boolean).join(' · '))}</p>${event.fase_anterior != null && event.fase_atual != null ? `<p>${esc(phase(event.fase_anterior))} → ${esc(phase(event.fase_atual))}</p>` : ''}${event.motivo ? `<p>${esc(event.motivo)}</p>` : ''}${event.registrado_em && event.registrado_em !== event.efetivo_em ? `<p>Registrado em ${date(event.registrado_em)}</p>` : ''}</li>`).join('')}</ol>` : empty('Nenhuma movimentação registrada.');
}

function pagination(resource, action) {
  const total = Number(resource?.total || 0);
  const offset = Number(resource?.offset || 0);
  const length = list(resource?.items).length;
  if (total <= length && offset === 0) return '';
  return `<div class="pagination">${offset > 0 ? button('← Anterior',action,-1) : ''}<small>${offset+1}–${offset+length} de ${total}</small>${offset + length < total ? button('Próxima →',action,1) : ''}</div>`;
}

function viewDetail() {
  const lot = resources.lot;
  const measures = resources.readings;
  const latest = list(measures?.items).reduce((result, reading) => !result || Date.parse(reading.data_hora) > Date.parse(result.data_hora) ? reading : result, null);
  const moves = [['retornar','Retornar fase'],['confirmar-transferencia','Confirmar transferência'],['validar-despacho','Validar despacho'],['preparar','Registrar preparação'],['carregar','Registrar carregamento'],['despachar','Confirmar despacho'],['receber','Registrar recebimento']];
  const actions = moves.filter(([command]) => can(lot,command) && (command !== 'preparar' || !lot.preparedAt))
    .map(([command,label]) => button(label,command,lot.id, command === 'retornar' ? '' : 'primary')).join('') + (can(lot,'editar') ? button('Editar lote','edit-lot',lot.id)+button('Arquivar lote','archive-lot',lot.id,'danger')+button('Histórico do cadastro','audit-lot',lot.id)+button('Histórico de arquivados','lookup-audit') : '');
  const tabs = [['visao','Acompanhamento'],['medicoes','Medições'],['historico','Histórico e responsáveis']];
  if (can(lot,'compartilhar')) tabs.push(['acessos','Compartilhamento']);
  if (!tabs.some(([name]) => name === detailTab)) detailTab = 'visao';
  let body;
  if (detailTab === 'historico') {
    body = panel('Rastreabilidade do lote', history(resources.history?.items) + pagination(resources.history,'history-page'));
  } else if (detailTab === 'acessos') {
    body = panel('Empresas participantes', table(['Empresa','Permissões','Situação','Ações'], list(resources.shares).map(share => `<tr><td>${esc(share.company || share.companyId)}</td><td>${esc(list(share.rights).join(', '))}</td><td>${tag(share.status, share.status === 'aceito' ? 'green' : '')}</td><td>${['pendente','aceito'].includes(share.status) ? button('Revogar','revoke-share',share.id,'danger') : ''}</td></tr>`), 'Nenhuma empresa tem acesso compartilhado.'), button('＋ Compartilhar lote','share',lot.id));
  } else {
    const temperatureStatus = lot.temperature == null ? tag('Sem medição') : outOfRange(lot) ? tag(lot.temperature < lot.range[0] ? 'Abaixo da faixa' : 'Acima da faixa','orange') : interval(lot) !== '—' ? tag('Dentro da faixa','green') : '';
    const latestAt = Date.parse(lot.latestAt);
    const last = `<div class="reading"><strong class="temperature ${outOfRange(lot) ? 'warn' : ''}">${formatTemp(lot.temperature)}</strong><span class="muted">Faixa esperada<br><b>${esc(interval(lot))}</b></span>${latest?.umidade_pct != null && Date.parse(latest.data_hora) === latestAt ? `<span class="last-humidity"><small>Umidade</small><br><b>${number(latest.umidade_pct)}%</b></span>` : ''}</div>`;
    const partial = measures?.total > list(measures?.items).length ? `<p class="muted">Gráfico com ${number(measures.items.length)} de ${number(measures.total)} leituras. Consulte a aba Medições para navegar pelo histórico.</p>` : '';
    const measurements = panel('Condições de conservação', last + (lot.monitoring?.message ? `<p class="notice">${esc(lot.monitoring.message)}</p>${permitted('operar') && ['sem_sensor','aguardando_leitura','sem_leituras_no_lote'].includes(lot.monitoring.state) ? '<a class="btn" href="#ambientes">Conferir ambiente e sensor ↗</a>' : ''}` : '') + (lot.latestAt ? `<p class="muted">Última medição em ${date(lot.latestAt)}</p>` : '') + partial + ((permitted('operar') || permitted('integrar')) ? `<div class="actions section-space">${button('Atualizar medições · ThingSpeak','sync')}</div>` : '') + '<div id="readings-chart"></div>', temperatureStatus);
    const supplement = detailTab === 'medicoes' ? panel('Leituras e origem', readingsTable(measures?.items, lot) + pagination(measures, 'readings-page'), list(measures?.items).length ? button('Exportar CSV','export-readings',lot.id) : '') : panel('Últimas movimentações', history(list(resources.history?.items).slice(0,4)), '<button class="btn text" data-detail="historico">Ver histórico ↗</button>');
    const responsibility = panel('Responsabilidade atual', `${lot.owner ? `<div class="actions"><span class="avatar" aria-hidden="true">${esc(initials(lot.owner))}</span><strong>${esc(lot.owner)}</strong></div>` : empty('Responsabilidade ainda não registrada.')}${info('Ambiente e sensor',lot.sensor)}${lot.waitMinutes != null ? info('Espera antes da saída',`${number(lot.waitMinutes)} min`) : ''}${lot.tripId || lot.trip ? `<div class="info-row"><span>Viagem</span><a href="#viagem/${key(lot.tripId || lot.trip)}">${esc(lot.tripId || lot.trip)} ↗</a></div>` : info('Viagem','A atribuir')}`);
    const analysis = measures?.analysis || lot.analysis;
    const risk = analysis && typeof analysis === 'object' ? panel('Risco acumulado', analysisHTML(analysis,lot.seal)) : '';
    const ownLot = can(lot,'compartilhar');
    const publicActions = `${lot.publicCode && can(lot,'etiquetas') ? button('Gerar etiqueta','qr-lot',lot.id) : ''}${lot.publicCode ? button('Página pública ↗','open-public',lot.id) : ''}${can(lot,'laudo') ? `<a class="btn" href="#laudo/${key(lot.id)}">Consultar laudo ↗</a>` : ''}${can(lot,'laudo') && ownLot ? button('Gerar link de laudo','issue-report',lot.id) + button('Revogar links','revoke-report',lot.id,'danger') : ''}`;
    const tripLink = lot.tripId || lot.trip;
    const mapHint = panel('Localização da carga', tripLink ? `${can(lot,'rota') && resources.lotTrip ? '<div id="route-map" class="map" aria-label="Mapa da viagem vinculada ao lote"></div><p id="map-state" role="status" class="map-key"></p>' : `<p>${esc(resources.lotMapError || 'Seu acesso não permite consultar a localização desta viagem.')}</p>`}<p>As posições pertencem à viagem e dependem de uma fonte de localização ativa.</p>${can(lot,'rota') ? `<a class="btn" href="#viagem/${key(tripLink)}">Abrir viagem e iniciar rastreio ↗</a>` : ''}` : '<p>Este lote ainda não está vinculado a uma viagem. Na preparação, o ambiente fornece as medições; a rota ficará disponível após o carregamento em uma viagem.</p><a class="btn" href="#viagens">Abrir viagens ↗</a>');
    const trace = panel('Rastreabilidade', info('Cliente',lot.client) + info('Destino',lot.destination) + (publicActions ? `<div class="actions section-space">${publicActions}</div>` : ''));
    body = `<div class="columns"><div class="stack">${measurements}${supplement}</div><div class="stack">${responsibility}${mapHint}${risk}${trace}</div></div>`;
  }
  const subtitle = [lot.id, lot.boxes != null ? `${number(lot.boxes)} caixas` : '', lot.weightKg != null ? `${number(lot.weightKg)} kg` : lot.weight].filter(Boolean).join(' / ');
  shell('<a href="#lotes" class="btn text">← Todos os lotes</a>' + heading(lotName(lot) || lot.id, subtitle, actions) + flow(lot)
    + (lot.pending ? '<div class="notice"><p><strong>Em trânsito · despacho a validar.</strong> A confirmação de quem assumiu a carga está pendente.</p></div>' : '')
    + `${lot.phase===0 ? '<p class="muted">Preparação é a fase inicial: não há fase anterior para retornar.</p>' : !can(lot,'retornar') ? '<p class="muted">Retorno de fase indisponível para seu acesso ou para o estado atual do lote.</p>' : ''}<nav class="tabbar" aria-label="Detalhes do lote">${tabs.map(([name,label]) => `<button type="button" data-detail="${name}" class="${detailTab === name ? 'active' : ''}" aria-pressed="${detailTab === name}">${label}</button>`).join('')}</nav>${body}`, 'lotes',lot.id);
  if (['visao','medicoes'].includes(detailTab)) {
    const cleanChart=drawReadings(list(measures?.items),list(resources.history?.items),lot,{initialPeriod:'3'});
    const cleanMap=resources.lotTrip && can(lot,'rota') ? drawMap(resources.lotTrip,resources.positions,resources.positionError,false,false,detailMapViewport) : null;
    currentMapViewport=cleanMap?.viewport;
    detailMapViewport=undefined;
    cleanupView=()=>{cleanChart?.();cleanMap?.();currentMapViewport=undefined;};
  }
  attachRefresh('lote');
}

function analysisHTML(analysis, seal) {
  const category = seal?.elegivel === true ? analysis.nivel?.replaceAll('_',' ') : analysis.amostras ? 'Avaliação pendente' : 'Sem medições';
  const entries = [['Exposição ao calor',analysis.graus_hora_acima], ['Exposição ao frio',analysis.graus_hora_abaixo]];
  const details = analysis.amostras ? entries.filter(([,value]) => typeof value === 'number').map(([label,value]) => info(label, `${number(value)} °C·h`)).join('') : '';
  const stages = list(analysis.etapas);
  const gaps = list(analysis.lacunas);
  const stagesHTML = stages.length ? `<details class="section-space"><summary>Exposição por etapa</summary>${table(['Etapa','Responsável','Calor','Frio'],stages.map(stage=>`<tr><td>${esc(phase(stage.fase))}</td><td>${esc(stage.responsavel || '—')}</td><td>${number(stage.graus_hora_acima)} °C·h</td><td>${number(stage.graus_hora_abaixo)} °C·h</td></tr>`))}</details>` : '';
  const gapsHTML = gaps.length ? `<details class="section-space"><summary>Períodos sem cobertura contínua</summary>${table(['Etapa','De','Até'],gaps.map(gap=>`<tr><td>${esc(phase(gap.fase))}</td><td>${date(gap.inicio)}</td><td>${date(gap.fim)}</td></tr>`))}</details>` : '';
  const observations = analysis.amostras ? info('Leituras fora da faixa',number(analysis.amostras_fora_faixa)) : '';
  // Perfil de falha (K-Means). O backend so o preenche com o lote na fase 3
  // (Recebido); aqui basta a presenca do campo.
  const profile = analysis.perfil_rotulo
    ? `${info('Perfil de falha', analysis.perfil_rotulo)}${analysis.perfil_acao ? `<p class="section-space">${esc(analysis.perfil_acao)}</p>` : ''}`
    : '';
  return `${tag(category || 'Avaliação pendente', seal?.elegivel === true ? ({VERDE:'green',AMARELO:'orange',LARANJA:'orange',VERMELHO:'red'})[analysis.nivel] : '')}${details}${observations}${profile}${seal?.elegivel === true && analysis.recomendacao ? `<p class="section-space">${esc(analysis.recomendacao)}</p>` : ''}${stagesHTML}${gapsHTML}`;
}

function viewReport() {
  const report = resources.report;
  const revision = report.revision;
  const reportHref = `#laudo/${key(report.id)}`;
  const latest = report.latestIssuedRevision;
  const status = revision ? `Revisão ${revision.id} · Emitida em ${date(revision.issuedAt)}` : latest ? `Última revisão emitida em ${date(latest.issuedAt)}.${report.hasUnissuedChanges ? ' Há dados posteriores à emissão.' : ''}` : 'Dados atuais do lote';
  const revisions = resources.revisions ? panel('Revisões emitidas',table(['Revisão','Emissão','Motivo','Medições'],list(resources.revisions).map(item=>`<tr><td><a href="${reportHref}/${key(item.id)}">Revisão ${esc(item.id)} ↗</a></td><td>${date(item.issuedAt)}</td><td>${esc(item.reason || '—')}</td><td>${number(item.readingCount)}</td></tr>`),'Nenhum laudo foi emitido.')) : '';
  const section = `<a class="btn text" href="${revision ? reportHref : `#lote/${key(report.id)}`}">← ${revision ? 'Ver laudo atual' : 'Voltar ao lote'}</a>${heading('Laudo de conservação',`${report.id} · ${report.fruit} · ${status}`)}${panel('Risco acumulado',analysisHTML(report.analysis || {},report.seal))}<div class="stack section-space">${panel('Medições','<div id="readings-chart"></div>')}${panel('Histórico',history(report.events))}${revisions}</div>`;
  shell(section,'lotes','Laudo');
  cleanupView = drawReadings(list(report.readings),list(report.events),report);
}

const tripStatus = trip => typeof trip.phase === 'number' ? phase(trip.phase) : ({planejada:'Planejada', aguardando:'Aguardando despacho',em_transito:'Em trânsito',concluida:'Concluída'})[trip.phase] || trip.phase || '—';
const tripRoute = trip => [trip.origin, ...list(trip.stops).map(stop => stop.name)].filter(Boolean).join(' → ');
function viewTrips() {
  const rows = list(resources.trips).map(trip => `<tr data-catalog-row><td><a href="#viagem/${key(trip.id)}"><strong>${esc(trip.id)} ↗</strong></a></td><td><strong>${esc(trip.vehicle || '—')}</strong><small>${esc(trip.carrier)}</small></td><td>${esc(tripRoute(trip) || '—')}</td><td>${list(trip.lotIds).length}</td><td>${tag(tripStatus(trip),'blue')}</td></tr>`);
  shell(heading('Viagens','Veículos, lotes embarcados e entregas em um só lugar.', permitted('operar') ? button('＋ Nova viagem','new-trip',null,'primary') : '') + filterControl('Filtrar viagens') + `<section class="panel">${table(['Viagem','Veículo e transportadora','Percurso','Lotes visíveis','Situação'],rows,'Nenhuma viagem disponível.')}</section>`, 'viagens','Viagens');
}

function viewTrip() {
  const trip = resources.trip;
  const operate = list(trip.permissions).includes('operar');
  const track = operate && !activeTracking && (!trip.tracking || trip.tracking.source === 'celular') ? button(trip.tracking ? 'Retomar rastreio no celular' : 'Iniciar rastreio no celular','start-tracking',trip.id,'primary') : '';
  const linked = list(resources.lots).filter(lot => String(lot.tripId || lot.trip) === String(trip.id) || list(trip.lotIds).some(id => String(id) === String(lot.id)));
  const stops = list(trip.stops).map(stop => `<div class="stop"><span class="stop-point" aria-hidden="true"></span><div><strong>${esc(stop.name)}</strong>${stop.receivedAt ? `<small>Recebimento em ${date(stop.receivedAt)}</small>` : ''}</div></div>`).join('');
  const mapMarkup = `<p>GPS no celular: use um endereço seguro (HTTPS), permita a localização e mantenha esta página aberta durante a coleta.</p>${!window.isSecureContext && operate ? '<p class="notice" role="status">Este endereço permite consultar o mapa, mas a coleta de GPS exige HTTPS.</p>' : ''}<div id="route-map" class="map" aria-label="Posições registradas da viagem"></div><p id="map-state" role="status" class="map-key"></p><div class="actions section-space">${button('Atualizar mapa e posições','refresh')}</div><div id="position-list"></div>`;
  const stop = operate && trip.tracking && !activeTracking ? button('Encerrar fonte ativa','stop-remote-tracking',trip.id) : '';
  const dispatch = operate && linked.some(lot=>can(lot,'despachar')) ? button('Despachar viagem','dispatch-trip',trip.id) : '';
  shell('<a href="#viagens" class="btn text">← Todas as viagens</a>' + heading(`Viagem ${trip.id}`, [trip.vehicle, trip.carrier, tripStatus(trip)].filter(Boolean).join(' · '), dispatch + track + stop + (operate ? maintenance('trip',trip.id) : ''))
    + `<div class="columns">${panel('Localização da viagem',mapMarkup)}<div class="stack">${panel('Paradas previstas',trip.origin ? info('Origem',trip.origin) + (stops || empty('Nenhuma parada cadastrada.')) : stops || empty('Nenhuma parada cadastrada.'))}${panel('Responsabilidade',info('Transportadora',trip.carrier) + info('Responsável',trip.responsible) + info('Fonte de localização',trip.source === 'celular' ? 'Celular' : trip.source === 'externa' ? 'Sistema externo' : null) + (trip.tracking?.actor ? info('Fonte ativada por',trip.tracking.actor) : ''))}</div></div><section class="panel section-space"><div class="panel-head"><h2>Lotes da viagem</h2></div>${lotTable(linked)}</section>`, 'viagens', trip.id);
  cleanupView = drawMap(trip, resources.positions, resources.positionError, true);
}

const environmentType = value => ({camara:'Câmara fria',compartimento:'Compartimento'})[value] || value || 'Ambiente';
function viewEnvironments() {
  const cards = list(resources.environments).map(item => `<section class="panel environment" data-catalog-row><span class="environment-symbol" aria-hidden="true">${item.type === 'camara' ? '❄' : '▧'}</span><h2>${esc(item.name)}</h2><p class="muted">${esc(environmentType(item.type))}</p>${info('Sensor',item.sensor || item.sensorId)}${info('Lotes associados',list(item.lotIds).join(', ') || 'Nenhum')}${permitted('operar') ? `<div class="actions section-space">${maintenance('environment',item.id)}</div>` : ''}</section>`).join('');
  const sensors = list(resources.sensors).map(sensor => `<tr data-catalog-row><td><strong>${esc(sensor.name)}</strong>${sensor.channel ? `<small>Canal ${esc(sensor.channel)}</small>` : ''}</td><td>${esc(sensor.type === 'thingspeak' ? 'ThingSpeak' : sensor.type === 'manual' ? 'Manual' : sensor.type)}</td><td>${esc(list(resources.environments).find(item => item.id === sensor.environmentId)?.name || 'Sem vínculo')}</td><td>${date(sensor.latestAt)}</td><td><div class="actions">${permitted('operar') ? (sensor.environmentId ? button('Mover vínculo','link-sensor',sensor.id)+button('Desvincular','unlink-sensor',sensor.id) : button('Vincular','link-sensor',sensor.id)) + (sensor.type === 'manual' ? button('Registrar leitura','manual-reading',sensor.id) : '') + maintenance('sensor',sensor.id) : ''}</div></td></tr>`);
  shell(heading('Ambientes e sensores','Acompanhe as fontes de medição da operação.',permitted('operar') ? button('＋ Novo ambiente','new-environment',null,'primary') : '') + filterControl('Filtrar ambientes e sensores') + (cards ? `<div class="cards-three">${cards}</div>` : panel('Ambientes',empty('Nenhum ambiente cadastrado.')))
    + `<section class="panel section-space"><div class="panel-head"><h2>Sensores cadastrados</h2><div class="actions">${permitted('operar') ? button('＋ Novo sensor','new-sensor') : ''}${(permitted('integrar') || permitted('operar')) && list(resources.sensors).some(sensor=>sensor.type==='thingspeak') ? button('Sincronizar ThingSpeak','sync') : ''}</div></div>${table(['Sensor','Fonte','Ambiente','Última medição','Ações'],sensors,'Nenhum sensor cadastrado.')}</section>`, 'ambientes','Ambientes e sensores');
  attachRefresh('ambientes');
}

function viewAlerts() {
  const alerts = list(resources.alerts);
  const labels = {aberta:'Aberta',reconhecida:'Reconhecida',resolvida:'Resolvida'};
  shell(heading('Alertas de conservação','Acompanhe e trate as ocorrências registradas nos lotes.') + panel('Ocorrências', alerts.map(alert => `${alertRow(alert)}<div class="actions alert-actions">${alert.status ? tag(labels[alert.status] || alert.status, alert.status === 'resolvida' ? 'green' : 'orange') : ''}${permitted('operar') && alert.status !== 'resolvida' ? button('Tratar alerta','treat-alert',alert.id ?? alert._id) : ''}</div>`).join('') || empty('Nenhum alerta registrado.')), 'alertas','Alertas');
}

function labelHTML(lot, config) {
  const url = publicUrl(lot.publicCode, config);
  return `<article class="qr-label"><div class="qr-image" data-qr="${esc(url)}" aria-label="Código QR para a página pública"></div><div><small>PLANTSYNC</small><h3>${esc(lot.id)}</h3><p>${esc(lotName(lot))}</p>${lot.producer ? `<small>${esc(lot.producer)}</small>` : ''}${lot.origin ? `<small>${esc(lot.origin)}</small>` : ''}<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="qr-link">Conferir página pública ↗</a></div></article>`;
}

function fillQR(container) {
  container.querySelectorAll('[data-qr]').forEach(element => {
    if (!globalThis.QRCode) throw new Error('A geração de códigos QR está indisponível.');
    new globalThis.QRCode(element, {text:element.dataset.qr, width:100, height:100, colorDark:'#20352d', colorLight:'#ffffff', correctLevel:globalThis.QRCode.CorrectLevel.M});
  });
}

const eligible = () => list(resources.lots).filter(lot => lot.publicCode && can(lot,'etiquetas'));
function viewLabels() {
  const lots = eligible();
  const checked = lots.filter(lot => selected.has(lot.id));
  shell(heading('Etiquetas e QR','Selecione os lotes, confira os vínculos e prepare a impressão.', checked.length ? button(`Imprimir ${checked.length} ${checked.length === 1 ? 'etiqueta' : 'etiquetas'}`,'print',null,'primary') : '')
    + `<section class="panel"><div class="panel-head"><h2>Selecionar lotes</h2>${lots.length ? button('Selecionar todos','select-all') : ''}</div>${lotTable(lots,true)}</section><div class="heading section-space"><h2>Prévia de impressão</h2><small>A4 · etiquetas individuais</small></div><div class="label-grid">${checked.map(lot => labelHTML(lot,resources.qrConfig)).join('') || empty('Selecione um lote para visualizar a etiqueta.')}</div>`, 'etiquetas','Etiquetas QR');
  fillQR(app);
}

function viewSettings() {
  const data = settingsView({tab:preferences, resources, person:profile(), enterprise:company(), permitted});
  shell(heading('Configurações','Gerencie sua conta e a operação da empresa.') + data, 'configuracoes', 'Configurações');
}

function viewPlatform() {
  const rows = list(resources.companies).map(item => `<tr><td><strong>${esc(item.nome)}</strong></td><td>${tag(item.ativo ? 'Ativa' : 'Inativa',item.ativo ? 'green' : '')}</td><td><div class="actions">${button('Editar','edit-company',item.id)}${item.ativo ? button('Convidar administrador','invite-company-admin',item.id)+button('Desativar empresa','deactivate-company',item.id,'danger') : ''}</div></td></tr>`);
  shell(heading('Empresas na plataforma','Cadastro e situação das organizações.',button('＋ Nova empresa','new-company',null,'primary')) + `<section class="panel">${table(['Empresa','Situação','Ações'],rows,'Nenhuma empresa cadastrada.')}</section>`, 'empresas','Empresas');
}

function failure(error, screen) {
  shell(heading(error.status === 403 ? 'Acesso indisponível' : 'Não foi possível abrir esta página', error.message, button('Tentar novamente','refresh')),'',nav.find(([path])=>path === screen)?.[2] || 'Operação');
}

async function positions(id, signal) {
  try {
    const path = `${tripPath(id)}/posicoes?limit=500`;
    const data = await api(path,{signal});
    return {positions:data.total>500 ? await api(`${path}&offset=${data.total-500}`,{signal}) : data};
  }
  catch (error) {
    if (error.name === 'AbortError') throw error;
    return {positionError:error.status === 403 ? 'As posições desta viagem não estão disponíveis para sua conta.' : error.message};
  }
}

const fetchRoutes = {
  inicio: {},
  viagens: {trips:'/viagens'}, ambientes: {environments:'/ambientes',sensors:'/sensores'},
  alertas: {alerts:'/alertas'}, etiquetas: {lots:'/lotes'}, empresas: {companies:'/empresas'}
};
const views = {inicio:viewOverview,lotes:viewLots,lote:viewDetail,laudo:viewReport,viagens:viewTrips,viagem:viewTrip,ambientes:viewEnvironments,alertas:viewAlerts,etiquetas:viewLabels,configuracoes:viewSettings,empresas:viewPlatform};

async function loadData(screen, id, signal, modifier) {
  const endpoints = {...fetchRoutes[screen]};
  if (screen === 'lotes') {
    readLotQuery(route()[3] || '');
    if(lotFilterError)return {lots:[]};
    endpoints.lots = lotListPath();
  }
  if (screen === 'lote') {
    const path = lotPath(id);
    const lot = await api(path,{signal});
    if (detailTab === 'acessos' && can(lot,'compartilhar')) endpoints.shares = `${path}/compartilhamentos`;
    else {
      endpoints.history = `${path}/historico?limit=100&offset=${historyOffset}`;
      if (detailTab !== 'historico') {
        const offset = readingsOffset ?? Math.max(0,Math.floor(((lot.analysis?.amostras || 1)-1)/500)*500);
        endpoints.readings = `${path}/leituras?limit=500&offset=${offset}`;
      }
    }
    const entries = await Promise.all(Object.entries(endpoints).map(async ([label,path]) => [label,await api(path,{signal})]));
    const data={lot,...Object.fromEntries(entries)};
    const tripId=lot.tripId || lot.trip;
    if (tripId && can(lot,'rota') && ['visao','medicoes'].includes(detailTab)) {
      try { const [trip,location]=await Promise.all([api(tripPath(tripId),{signal}),positions(tripId,signal)]);Object.assign(data,{lotTrip:trip},location); }
      catch(error){if(error.name==='AbortError')throw error;data.lotMapError=error.message;}
    }
    return data;
  }
  if (screen === 'viagem') Object.assign(endpoints,{trip:tripPath(id),lots:'/lotes'});
  if (screen === 'laudo') {
    const path = `${lotPath(id)}/laudo`;
    const report = await api(modifier ? `${path}/revisoes/${key(modifier)}` : path,{signal});
    const revisions = Object.hasOwn(report,'latestIssuedRevision') ? await api(`${path}/revisoes`,{signal}) : undefined;
    return {report,revisions};
  }
  if (screen === 'configuracoes') {
    if (preferences === 'perfil') endpoints.twoFactor = '/2fa/status';
    if (permitted('administrar') && preferences === 'equipe') Object.assign(endpoints,{team:'/equipe',invites:'/equipe/convites'});
    if (permitted('administrar') && preferences === 'papeis') endpoints.roles = '/papeis';
    if (permitted('administrar') && preferences === 'empresa') endpoints.enterprise = '/configuracoes/empresa';
    if (permitted('operar') && preferences === 'frutas') endpoints.fruits = '/frutas';
    if (permitted('administrar') && preferences === 'fluxo') endpoints.flow = '/configuracoes/fluxo';
    if (permitted('integrar') && preferences === 'integracoes') endpoints.integrations = '/integracoes';
    if (permitted('consultar') && preferences === 'acessos') endpoints.receivedShares = '/compartilhamentos';
  }
  const entries = await Promise.all(Object.entries(endpoints).map(async ([label,path]) => [label,await api(path,{signal,withoutCompany:screen === 'empresas'})]));
  const data = Object.fromEntries(entries);
  if (screen === 'viagem') Object.assign(data,await positions(id,signal));
  if (screen === 'etiquetas') data.qrConfig = await configPromise;
  return data;
}

function attachRefresh(screen) {
  const root=app.querySelector('main');
  const currentSession=session, enterprise=company()?.id, currentRoute=location.hash;
  const id=route()[1], tab=detailTab, offset=readingsOffset, historyPage=historyOffset;
  const valid=()=>session===currentSession&&company()?.id===enterprise&&location.hash===currentRoute&&root.isConnected&&detailTab===tab&&readingsOffset===offset&&historyOffset===historyPage;
  const busy=()=>document.hidden||modal.open||navigationOpen||Boolean(app.querySelector('button[data-action]:disabled'));
  const fingerprint=data=>JSON.stringify(data,(key,value)=>key==='ageSeconds'?undefined:value);
  const snapshot=fingerprint({data:resources,access:context});
  const status=document.createElement('p');status.dataset.refreshStatus='';status.setAttribute('role','status');status.className='muted';root.prepend(status);
  const stop=startRefresh({
    paused:busy,isCurrent:valid,
    fetchData:async signal=>{
      const [data,access]=await Promise.all([loadData(screen,id,signal),api('/contexto',{signal})]);
      return {data,access};
    },
    accept:({data,access})=>{
      status.textContent='';
      if(access?.empresa?.id!==enterprise){
        failure({status:403,message:'O acesso à empresa mudou. Selecione uma empresa novamente.'},screen);
        return;
      }
      const next=fingerprint({data,access});
      if(next===snapshot)return;
      const scroll=[scrollX,scrollY];
      const savedFocus=rememberFocus(app);
      const controls=[...root.querySelectorAll('input,select')].filter(el=>el.id||el.hasAttribute('data-catalog-filter')).map(el=>({id:el.id,filter:el.hasAttribute('data-catalog-filter'),value:el.value}));
      const opened=[...root.querySelectorAll('details')].map(el=>el.open);
      if(screen==='lote')detailMapViewport=currentMapViewport?.();
      context=access;
      const rule=nav.find(([path])=>path===screen)?.[3];
      if(rule&&!permitted(rule)){
        failure({status:403,message:'Seu acesso a esta página foi revogado.'},screen);
        return;
      }
      resources=data;
      views[screen]();
      for(const item of controls){
        const target=item.filter?app.querySelector('[data-catalog-filter]'):document.getElementById(item.id);
        if(!target)continue;
        target.value=item.value;
        target.dispatchEvent(new Event(item.filter?'input':'change',{bubbles:true}));
      }
      app.querySelectorAll('main details').forEach((el,index)=>{el.open=opened[index]||false;});
      restoreFocus(app,savedFocus);
      scrollTo(...scroll);
    },
    onError:error=>{
      if([401,403,404].includes(error.status)){failure(error,screen);return;}
      status.textContent='Não foi possível atualizar os dados agora. As informações anteriores foram mantidas; tentaremos novamente.';
    }
  });
  const clean=cleanupView;
  cleanupView=()=>{stop();clean?.();};
}

async function load({focus} = {}) {
  setNavigation(false,false);
  cleanupView?.();
  cleanupView=undefined;
  request?.abort();
  lotRequest?.abort();
  clearTimeout(lotSearchTimer);
  request = new AbortController();
  const {signal} = request;
  const currentSession = session;
  let [screen,id,modifier] = route();
  if (session && focus) {
    viewLoading.textContent = 'Carregando…';
    const previous = app.querySelector('main');
    previous?.setAttribute('aria-busy','true');
    previous?.setAttribute('inert','');
  }
  try {
    if (!session) { login(); return; }
    const checked = await Promise.all([session.companyId == null ? null : api('/contexto',{signal}), currentProfile || api('/perfil',{signal,withoutCompany:true})]);
    if (signal.aborted || currentSession !== session) return;
    [context,currentProfile] = checked;
    setTimezone(currentProfile.fuso);
    if (screen === 'aceitar-convite') {
      screen = 'configuracoes';
    }
    if (screen === 'login' || !views[screen]) screen = 'inicio';
    if (screen === 'inicio' && !company() && profile()?.plataforma) screen = 'empresas';
    if (screen === 'inicio' && company() && !permitted('consultar')) screen = 'configuracoes';
    if (!company() && !['configuracoes','empresas'].includes(screen)) {
      shell(heading('Sua conta está ativa','Selecione uma empresa ou aceite um convite para abrir a operação.',button('Aceitar convite','accept-invite')), '', 'Conta');
      return;
    }
    const rule = nav.find(([path]) => path === screen)?.[3];
    if ((rule && !permitted(rule)) || (screen === 'empresas' && !profile()?.plataforma)) {
      shell(heading('Acesso indisponível','Sua conta não tem acesso a esta página.'),'','Operação');
      return;
    }
    const data = await loadData(screen,id,signal,modifier);
    if (signal.aborted || currentSession !== session) return;
    resources = data;
    views[screen]();
    if (route()[0] === 'aceitar-convite' && !modal.open) await handleAction('accept-invite');
  } catch (error) {
    if (error.name === 'AbortError' || signal.aborted || currentSession !== session) return;
    failure(error,screen);
  } finally {
    if (!signal.aborted) {
      viewLoading.textContent = '';
      const main = app.querySelector('main');
      main?.removeAttribute('aria-busy');
      main?.removeAttribute('inert');
      if (focus && !modal.open) (app.querySelector(focus) || main)?.focus({preventScroll:true});
    }
  }
}

function downloadReadings() {
  const fields = ['data_hora','temperatura_c','umidade_pct','luminosidade_lux','fonte','ambiente','fase'];
  const escapeCell = value => {
    const input = String(value ?? '');
    const safe = typeof value === 'string' && /^[\s]*[=+@-]/.test(input) ? `'${input}` : input;
    return `"${safe.replaceAll('"','""')}"`;
  };
  const content = [fields.join(';'), ...list(resources.readings?.items).map(item => fields.map(field => escapeCell(item[field])).join(';'))].join('\r\n');
  const href = URL.createObjectURL(new Blob(['\uFEFF',content], {type:'text/csv;charset=utf-8'}));
  const anchor = Object.assign(document.createElement('a'), {href,download:`plantSync-${resources.lot.id}-leituras.csv`});
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(href),1000);
}

async function chooseCompany(values) {
  const next = list(session?.empresas).find(item => String(item.id) === String(values.companyId));
  if (!next) throw new Error('Escolha uma empresa autorizada.');
  if (next.id === session.companyId) return;
  await closeTracking('Troca de empresa pelo operador.');
  setSession({...session, companyId:next.id});
  context = undefined;
  resources = {};
  lotOffset = 0;
  selected.clear();
  preferences = 'perfil';
  commit('<main id="conteudo" class="main"><p role="status">Abrindo a empresa…</p></main>');
  navigate('inicio');
}

async function handleAction(action, id, opener) {
  if(action==='nav-toggle'){setNavigation(!navigationOpen);return;}
  if(action==='nav-close'){setNavigation(false);return;}
  if(action==='company'||action==='logout')setNavigation(false);
  if (action === 'close') { modal.close(); return; }
  if (action === 'refresh') { await load({focus:'#conteudo'}); return; }
  if (action === 'lot-page') {
    if (document.getElementById('lot-results')?.hasAttribute('aria-busy')) return;
    await refreshLots(Math.max(0, lotOffset + Number(id) * lotPageSize), Number(id));
    return;
  }
  if (action === 'logout') {
    cleanupView?.();cleanupView=undefined;
    const previous = session;
    await closeTracking('Sessão encerrada pelo operador.');
    try { await post('/logout',undefined,{withoutCompany:true}); }
    finally {
      if (session === previous) setSession(null);
      context = undefined;
      currentProfile = undefined;
      selected.clear();
      navigate('login');
    }
    return;
  }
  if (action === 'readings-page') { readingsOffset = Math.max(0,(resources.readings?.offset || 0) + Number(id)*500); await load(); return; }
  if (action === 'history-page') { historyOffset = Math.max(0,historyOffset + Number(id)*100); await load(); return; }
  if (action === 'start-tracking') { await startTracking(resources.trip); await load(); return; }
  if (action === 'retry-position') { await retryPosition(); return; }
  if (action === 'stop-tracking') { await closeTracking(); toast('Rastreio encerrado.'); await load(); return; }
  if (action === 'sync') {
    const result = await post('/sincronizar');
    const totals = list(result.canais).reduce((sum,item)=>sum+Number(item.novas || 0),0);
    const failures = list(result.falhas).length;
    toast(`${totals} novas leituras.${failures ? ` Falha em ${failures} ${failures === 1 ? 'sensor' : 'sensores'}.` : ''}`);
    await load();
    return;
  }
  if (action === 'export-readings') { downloadReadings(); return; }
  if (action === 'select-all') { eligible().forEach(lot => selected.add(lot.id)); viewLabels(); return; }
  if (action === 'qr-lot') { selected.add(resources.lot.id); navigate('etiquetas'); return; }
  if (action === 'open-public') { window.open(publicUrl(resources.lot.publicCode,await configPromise),'_blank','noopener,noreferrer'); return; }
  if (action === 'print') {
    const target = document.getElementById('print-area');
    target.innerHTML = eligible().filter(lot => selected.has(lot.id)).map(lot => labelHTML(lot,resources.qrConfig)).join('');
    fillQR(target);
    window.print();
    return;
  }
  if (opener && !modal.open) modalOpener = opener;
  await openAction(action,id,{resources,modal,chooseCompany,profile,company,permitted,refresh:load,
    updateProfile: async data => { currentProfile = data; await load(); }});
}

function finishLogin(data) {
  if (data?.mfa_required && data.mfa_token) {
    pendingMfaToken = data.mfa_token;
    loginNotice = '';
    login();
    app.querySelector('[name="otp_code"]')?.focus();
    return;
  }
  pendingMfaToken = '';
  const companies = list(data.empresas);
  setSession({...data,companyId:companies[0]?.id ?? null});
  context = undefined;
  currentProfile = undefined;
  lotOffset = 0;
  loginNotice = '';
  if (location.hash && route()[0] !== 'login') load();
  else navigate('inicio');
}

document.addEventListener('click', event => {
  if (event.target.closest('.skip-link')) {
    event.preventDefault();
    document.getElementById('conteudo')?.focus();
    return;
  }
  const control = event.target.closest('button');
  if (!control) return;
  const {action,id,detail,settings,view} = control.dataset;
  if (action === 'cancel-mfa') {
    pendingMfaToken = '';
    loginNotice = '';
    login();
    return;
  }
  if (detail) {
    detailTab = detail;
    readingsOffset = null;
    historyOffset = 0;
    load({focus:`.tabbar [data-detail="${CSS.escape(detail)}"]`});
  }
  if (settings) {
    preferences = settings;
    load({focus:`[data-settings="${CSS.escape(settings)}"]`});
  }
  if (view) {
    listMode = view === 'list';
    document.getElementById('lot-results').innerHTML = lotBoard();
    for (const option of document.querySelectorAll('[data-view]')) {
      const active = option.dataset.view === view;
      option.classList.toggle('active',active);
      option.setAttribute('aria-pressed',String(active));
    }
  }
  if (action && !control.disabled) {
    control.disabled = true;
    handleAction(action,id,control).catch(error => toast(error.message)).finally(() => { control.disabled = false; });
  }
});

document.addEventListener('input', event => {
  if (event.target.matches('[data-catalog-filter]')) {
    const text=event.target.value.trim().toLocaleLowerCase('pt-BR');
    const rows=[...document.querySelectorAll('[data-catalog-row]')];
    rows.forEach(row=>{row.hidden=!row.textContent.toLocaleLowerCase('pt-BR').includes(text);});
    const status=document.querySelector('[data-filter-empty]');if(status) status.hidden=!rows.length || rows.some(row=>!row.hidden);
    return;
  }
  if (event.target.id !== 'lot-search') return;
  search = event.target.value;
  writeLotQuery();
  lotRequest?.abort();
  clearTimeout(lotSearchTimer);
  document.getElementById('lot-results').setAttribute('aria-busy','true');
  lotSearchTimer = setTimeout(() => refreshLots(0),180);
});

document.addEventListener('change', event => {
  if (event.target.id === 'phase-filter') {
    phaseFilter = event.target.value;
    if(phaseFilter)lotFilters.fase=Number(phaseFilter);else delete lotFilters.fase;
    if(phaseFilter!=='3'){delete lotFilters.recebido_desde;delete lotFilters.recebido_ate;}
    lotFilterError='';
    lotOffset=0;
    writeLotQuery();
    clearTimeout(lotSearchTimer);
    load({focus:'#phase-filter'});
  }
  const id = event.target.dataset.select;
  if (id != null) {
    const lot = eligible().find(item => String(item.id) === id);
    if (!lot) return;
    if (event.target.checked) selected.add(lot.id); else selected.delete(lot.id);
    viewLabels();
    [...document.querySelectorAll('[data-select]')].find(input => input.dataset.select === id)?.focus();
  }
});

document.addEventListener('submit', async event => {
  if (event.target.dataset.form !== 'login') return;
  event.preventDefault();
  const form = event.target;
  const submit = form.querySelector('[type="submit"]');
  const errorElement = form.querySelector('[role="alert"]');
  if (submit.disabled) return;
  submit.disabled = true;
  errorElement.textContent = '';
  try {
    const values = Object.fromEntries([...new FormData(form)].filter(([,value]) => value !== ''));
    const result = pendingMfaToken
      ? await post('/2fa/verify-login',values,{anonymous:true,withoutCompany:true})
      : await post('/login',values,{anonymous:true});
    finishLogin(result);
  }
  catch (error) { errorElement.textContent = error.message; }
  finally { submit.disabled = false; }
});

window.addEventListener('hashchange', () => {
  detailTab = 'visao';
  readingsOffset = null;
  historyOffset = 0;
  load({focus:'#conteudo'});
});
window.addEventListener('plantsync:sessao-expirada', () => {
  context = undefined;
  currentProfile = undefined;
  resources = {};
  selected.clear();
  dropTracking();
  if (modal.open) modal.close();
  loginNotice = 'Sua sessão expirou. Entre novamente para continuar.';
  load();
});
window.addEventListener('plantsync:rastreio', showTracking);
window.addEventListener('plantsync:2fa-atualizado',()=>load());
window.addEventListener('plantsync:erro-rastreio',event=>{ toast(event.detail); load(); });
window.addEventListener('plantsync:posicao-enviada',event=>{ if (route()[0] === 'viagem' && route()[1] === event.detail) load(); });
modal.addEventListener('close',()=>{
  if (modal.open) return;
  modal.replaceChildren();
  const opener = modalOpener;
  modalOpener = undefined;
  requestAnimationFrame(()=>{
    const attributes = ['action','id','detail','settings','view'];
    const matches = candidate => attributes.every(attribute => candidate.dataset[attribute] === opener?.dataset[attribute]);
    const target = opener?.isConnected ? opener : opener ? [...app.querySelectorAll('button')].find(matches) : null;
    if (target?.isConnected && !target.disabled && target.getClientRects().length) target.focus({preventScroll:true});
    else if(mobileNavigation.matches)app.querySelector('[data-action="nav-toggle"]')?.focus({preventScroll:true});
  });
});
mobileNavigation.addEventListener('change',()=>setNavigation(false,false));
document.addEventListener('keydown',event=>{
  if(!navigationOpen)return;
  if(event.key==='Escape'){event.preventDefault();setNavigation(false);return;}
  if(event.key!=='Tab')return;
  const controls=[...app.querySelector('.sidebar').querySelectorAll('a[href],button:not(:disabled),[tabindex="0"]')].filter(control=>control.getClientRects().length);
  const first=controls[0],last=controls.at(-1);
  if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus();}
  else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus();}
});
load();
