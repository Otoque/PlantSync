import {api,list} from './produto-api.js';
import {date,empty,esc,number} from './produto-texto.js';
import {icon} from './produto-icones.js';
import {renderCycle} from './produto-ciclo.js';
import {createFleet} from './produto-frota.js';

export function overviewMarkup(canCreate){
 return `<div class="overview-v6"><section class="operation-opening"><div class="operation-intro"><span class="opening-kicker">VISÃO GERAL</span><h1>O caminho<br>dos seus lotes<span>.</span></h1><p>Da preparação ao recebimento,<br>sua operação em movimento.</p>${canCreate?`<button type="button" class="create-lot" data-action="new-lot"><span>${icon('mais')}</span>Preparar novo lote</button>`:''}</div><div data-overview-summary role="status">Carregando o ciclo da operação…</div></section>
 <section class="attention-line" data-overview-exceptions aria-label="Resumo de pendências"><p>Consultando pendências…</p></section>
 <div class="operation-detail"><section class="journey" aria-labelledby="fleet-title"><div class="journey-heading"><div><span class="eyebrow">ACOMPANHAMENTO</span><h2 id="fleet-title">Viagens em andamento</h2></div><a href="#viagens" class="text-link">Todas as viagens ${icon('seta')}</a></div><div class="fleet-toolbar"><button type="button" class="btn text" data-fleet-action="fit">${icon('recentrar')} Enquadrar todas</button><button type="button" class="btn text" data-fleet-action="retry-map">Recarregar mapa</button></div><p class="map-key" role="status" data-fleet-status>Consultando viagens…</p><div class="map fleet-map" id="route-map" data-fleet-map aria-label="Últimas posições autorizadas das viagens" hidden></div><div class="fleet-list" data-fleet-list aria-label="Viagens disponíveis"></div><section class="fleet-detail" data-fleet-detail hidden></section></section>
 <section class="next-actions" aria-labelledby="attention-title"><div class="action-heading"><span class="eyebrow">AGORA</span><h2 id="attention-title">O que precisa de você</h2></div><div data-overview-attention role="status">Consultando os lotes…</div></section></div>
 <section class="panel overview-lots"><div class="panel-head"><div><h2>Lotes recentes</h2><small>Recorte de até cinco registros disponíveis para sua conta.</small></div><a class="text-link" href="#lotes">Ver todos ${icon('seta')}</a></div><div data-overview-lots role="status">Carregando lotes…</div></section>
 <div class="overview-refresh"><p data-overview-updated role="status"></p><button type="button" class="btn" data-overview-action="refresh">Atualizar acompanhamento</button></div></div>`;
}

function replaceKeepingFocus(target,html){
 const active=document.activeElement;
 const href=target.contains(active)&&active.matches('a[href]')?active.getAttribute('href'):null;
 target.innerHTML=html;
 if(href)[...target.querySelectorAll('a[href]')].find(link=>link.getAttribute('href')===href)?.focus({preventScroll:true});
}

function exceptionHTML(summary){
 const values=summary.exceptions;
 if(!values)return '<p>Não foi possível consultar as pendências.</p>';
 return `<div class="attention-marker">${icon('alertas')}<strong>Fora do esperado</strong></div><a class="exception-link" href="#lotes?desvio_atual=true"><strong>${number(values.temperature)}</strong><span>leituras fora da faixa<small>Última medição disponível</small></span>${icon('seta')}</a><a class="exception-link" href="#lotes?despacho_pendente=true"><strong>${number(values.dispatchPending)}</strong><span>despachos a validar<small>Confirme a transferência</small></span>${icon('seta')}</a>`;
}

function attentionHTML(lots){
 if(!lots.length)return empty('Nenhum lote requer atenção neste momento.');
 return lots.map(lot=>{
  const thermal=typeof lot.temperature==='number'&&lot.range?.length===2&&(lot.temperature<lot.range[0]||lot.temperature>lot.range[1]);
  return `<article class="action-item"><div class="action-meta"><span class="action-dot ${thermal?'warm':''}"></span>${thermal?'CONSERVAÇÃO':'EXPEDIÇÃO'}</div><h3>${esc(lot.id)} · ${esc(lot.fruit)}</h3>${thermal?`<p>Última leitura fora da faixa.</p><div class="thermal-reading"><strong>${number(lot.temperature)}<span> °C</span></strong><span>Esperado<br><b>${lot.range.map(number).join(' a ')} °C</b></span></div><p class="muted">Medição em ${date(lot.latestAt)}${lot.monitoring?.state==='desatualizado'?' · Leitura antiga':''}</p>`:''}${lot.pending?'<p>Despacho a validar. Confirme a transferência de responsabilidade.</p>':''}<a class="action-link" href="#lote/${encodeURIComponent(lot.id)}">Abrir lote ${icon('seta')}</a></article>`;
 }).join('')+`<a class="all-actions" href="#lotes?atencao=true">Ver todos os lotes com pendências ${icon('seta')}</a>`;
}

export function startOverview(root,{isCurrent,onAccessError,renderLots}){
 const summaryTarget=root.querySelector('[data-overview-summary]');
 const exceptionsTarget=root.querySelector('[data-overview-exceptions]');
 const attentionTarget=root.querySelector('[data-overview-attention]');
 const lotsTarget=root.querySelector('[data-overview-lots]');
 const updated=root.querySelector('[data-overview-updated]');
 const refreshButton=root.querySelector('[data-overview-action]');
 let disposed=false,busy=false,timer,controller,failures=0,lastUpdated=null;
 let summaryLoaded=false,lotsLoaded=false,attentionLoaded=false;
 const active=()=>!disposed&&root.isConnected&&isCurrent();
 const fleet=createFleet(root,{isCurrent:active,onAccessError:accessError});
 function accessError(error){
  if(!active())return;
  destroy();root.replaceChildren();onAccessError(error);
 }
 async function loadFleet(signal){
  const trips=new Map(),cursors=new Set();
  let cursor=null,total=0,changed=false;
  try{do{
   if(!active()||signal.aborted)return;
   const query=new URLSearchParams({limit:100});if(cursor)query.set('cursor',cursor);
   const page=await api(`/painel/viagens?${query}`,{signal});
   if(!active()||signal.aborted)return;
   if(cursors.size&&page.total!==total)changed=true;
   total=page.total;
   for(const trip of list(page.items))trips.set(trip.id,trip);
   cursor=page.nextCursor;
   if(cursor&&cursors.has(cursor))throw new Error('A paginação das viagens não avançou. Atualize o acompanhamento.');
   if(cursor)cursors.add(cursor);
  }while(cursor);}catch(error){
   if(active()&&!signal.aborted&&trips.size&&![401,403].includes(error.status)){
    fleet.update([...trips.values()],{complete:false,retainPrevious:true,label:`Carga parcial: ${trips.size} de ${total} viagens conferidas. As demais entradas anteriores ainda não foram atualizadas.`});
   }
   throw error;
  }
  if(!active()||signal.aborted)return;
  const complete=!changed&&trips.size===total;
  fleet.update([...trips.values()],{complete,label:complete?`${trips.size} ${trips.size===1?'viagem em andamento':'viagens em andamento'} · Últimas posições recebidas`:`${trips.size} viagens carregadas · A lista mudou durante a consulta; nova conferência na próxima atualização.`});
 }
 async function refresh(){
  if(!active()||busy||document.hidden)return;
  clearTimeout(timer);busy=true;refreshButton.disabled=true;
  controller=new AbortController();
  const {signal}=controller;
  const timeout=setTimeout(()=>controller.abort(),15000);
  let errors=0,retryAfter=0;
  async function guard(task,onError){
   try{await task();}
   catch(error){
    if(!active())return;
    if([401,403].includes(error.status)){accessError(error);return;}
    errors++;
    retryAfter=Math.max(retryAfter,Number(error.retryAfter)||0);
    onError(error.name==='AbortError'?'A consulta excedeu o tempo. Tente atualizar novamente.':error.message);
   }
  }
  updated.textContent='Atualizando acompanhamento…';
  await Promise.all([
   guard(async()=>{
    const data=await api('/painel/resumo',{signal});if(!active()||signal.aborted)return;
    replaceKeepingFocus(summaryTarget,renderCycle(data));replaceKeepingFocus(exceptionsTarget,exceptionHTML(data));summaryLoaded=true;
   },message=>{if(!summaryLoaded){summaryTarget.textContent=message;exceptionsTarget.textContent='Pendências indisponíveis.';}}),
   guard(()=>loadFleet(signal),message=>{fleet.fail(`Não foi possível atualizar todas as viagens. ${message} Os dados anteriores, se houver, não foram atualizados.`);}),
   guard(async()=>{
    const data=await api('/lotes?limit=5&atencao=true',{signal});if(!active()||signal.aborted)return;
    replaceKeepingFocus(attentionTarget,attentionHTML(list(data)));attentionLoaded=true;
   },message=>{if(!attentionLoaded)attentionTarget.textContent=message;}),
   guard(async()=>{
    const data=await api('/lotes?limit=5',{signal});if(!active()||signal.aborted)return;
    replaceKeepingFocus(lotsTarget,renderLots(list(data)));lotsLoaded=true;
   },message=>{if(!lotsLoaded)lotsTarget.textContent=message;})
  ]);
  clearTimeout(timeout);
  busy=false;
  if(!active())return;
  refreshButton.disabled=false;
  failures=errors?failures+1:0;
  if(!errors)lastUpdated=new Date().toISOString();
  updated.textContent=errors?`Atualização parcial: ${errors} ${errors===1?'consulta falhou':'consultas falharam'}.${lastUpdated?` Última atualização completa em ${date(lastUpdated)}.`:''} Use “Atualizar acompanhamento” para tentar novamente.`:`Atualizado em ${date(lastUpdated)}. Nova consulta a cada 30 segundos enquanto esta tela estiver visível.`;
  if(!document.hidden)timer=setTimeout(refresh,Math.max(30000*Math.min(4,2**Math.max(0,failures-1)),retryAfter*1000));
 }
 function click(event){if(event.target.closest('[data-overview-action="refresh"]'))refresh();}
 function visibility(){clearTimeout(timer);if(!document.hidden&&!busy)refresh();}
 function destroy(){
  if(disposed)return;
  disposed=true;clearTimeout(timer);controller?.abort();fleet.destroy();
  root.removeEventListener('click',click);document.removeEventListener('visibilitychange',visibility);
 }
 root.addEventListener('click',click);document.addEventListener('visibilitychange',visibility);
 refresh();
 return destroy;
}
