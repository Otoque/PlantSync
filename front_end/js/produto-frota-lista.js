import {esc,date} from './produto-texto.js';
import {normalizeFleetPoint} from './produto-frota-dados.js';

export function renderFleetList(trips,selectedId,nowMs){
 if(!Array.isArray(trips)||!trips.length)return '<p class="empty">Nenhuma viagem em andamento.</p>';
 return `<ul>${trips.map(trip=>{
  if(typeof trip.id!=='string'||!trip.id.trim())return '';
  const point=normalizeFleetPoint(trip,nowMs);
  const state=!point?'Sem posição disponível':`${point.status==='stale'?'Posição antiga · ':''}${date(point.measuredAt)}`;
  return `<li><button type="button" data-select-trip="${esc(trip.id)}" aria-pressed="${trip.id===selectedId}"><span><strong>${esc(trip.id)}</strong>${trip.vehicle?`<small>${esc(trip.vehicle)}</small>`:''}<small>${esc(trip.origin||'Origem não informada')} → ${esc(trip.destination||'Destino não informado')}</small></span><span class="fleet-position ${point?.status==='stale'?'stale':''}">${esc(state)}</span></button></li>`;
 }).join('')}</ul>`;
}
