import {api,key,tripPath} from './produto-api.js';
import {date,esc,number} from './produto-texto.js';
import {normalizeFleetPoint} from './produto-frota-dados.js';
import {createFleetPopup} from './produto-frota-popup.js';
import {renderFleetList} from './produto-frota-lista.js';

export function createFleet(root,{isCurrent,onAccessError}={}){
 const container=root.querySelector('[data-fleet-map]');
 const list=root.querySelector('[data-fleet-list]');
 const detail=root.querySelector('[data-fleet-detail]');
 const status=root.querySelector('[data-fleet-status]');
 const markers=new Map();
 let trips=[],map,base,group,pathLayer,selectedId=null,historyRequest;
 let disposed=false,generation=0,fitted=false,tileFailed=false,coverage='',updateError='';
 const current=()=>!disposed&&root.isConnected&&(!isCurrent||isCurrent());
 function message(){
  if(!current())return;
  const missing=trips.filter(trip=>!normalizeFleetPoint(trip,Date.now())).length;
  status.textContent=[coverage,updateError,tileFailed?'Base cartográfica indisponível; use a lista.':'',missing?`${missing} ${missing===1?'viagem sem posição válida':'viagens sem posição válida'}.`:''].filter(Boolean).join(' · ');
 }
 function ensureMap(){
  if(map){container.hidden=false;return true;}
  if(!globalThis.L){tileFailed=true;message();return false;}
  container.hidden=false;
  const L=globalThis.L;
  map=L.map(container,{scrollWheelZoom:false,zoomAnimation:false,fadeAnimation:false,markerZoomAnimation:false});
  base=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
   maxZoom:19,referrerPolicy:'strict-origin-when-cross-origin',
   attribution:'&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a>'
  });
  base.on('loading',()=>{tileFailed=false;});
  base.on('tileerror',()=>{tileFailed=true;message();});
  base.on('load',message);
  base.addTo(map);
  group=L.featureGroup().addTo(map);
  pathLayer=L.featureGroup().addTo(map);
  map.setView([-14.2,-51.9],3);
  return true;
 }
 function fit(){
  if(group?.getBounds().isValid())map.fitBounds(group.getBounds(),{padding:[28,28],maxZoom:13});
 }
 function drawMarkers(complete){
  const valid=trips.map(trip=>({trip,point:normalizeFleetPoint(trip,Date.now())})).filter(item=>item.point);
  if(!valid.length&&!map){container.hidden=true;message();return;}
  if(!ensureMap())return;
  const ids=new Set(valid.map(item=>item.trip.id));
  for(const [id,marker] of markers){if(!ids.has(id)){group.removeLayer(marker);markers.delete(id);}}
  for(const {trip,point} of valid){
   let marker=markers.get(trip.id);
   const style={radius:trip.id===selectedId?9:7,color:'#fff',weight:2,fillColor:point.status==='stale'?'#976128':'#24644d',fillOpacity:1};
   if(!marker){marker=globalThis.L.circleMarker([point.latitude,point.longitude],style).addTo(group);marker.on('click',()=>select(trip.id));markers.set(trip.id,marker);}
   marker.setLatLng([point.latitude,point.longitude]).setStyle(style);
   marker.bindPopup(createFleetPopup(trip,select));
  }
  if(!fitted&&complete&&valid.length){fit();fitted=true;}
  map.invalidateSize({pan:false});
  message();
 }
 function renderList(){
  const focused=list.contains(document.activeElement)?document.activeElement.closest('[data-select-trip]')?.dataset.selectTrip:null;
  list.innerHTML=renderFleetList(trips,selectedId,Date.now());
  if(focused)[...list.querySelectorAll('[data-select-trip]')].find(row=>row.dataset.selectTrip===focused)?.focus({preventScroll:true});
 }
 function clearSelection(){
  const oldId=selectedId,restoreFocus=detail.contains(document.activeElement);
  generation++;
  historyRequest?.abort();
  pathLayer?.clearLayers();
  selectedId=null;
  detail.hidden=true;
  detail.replaceChildren();
  renderList();
  drawMarkers(false);
  if(restoreFocus){const row=[...list.querySelectorAll('[data-select-trip]')].find(item=>item.dataset.selectTrip===oldId);(row||root.querySelector('[data-fleet-action=fit]'))?.focus({preventScroll:true});}
 }
 function drawHistory(items,fitSelection){
  pathLayer?.clearLayers();
  if(!ensureMap())return;
  let coords=[],previous;const bounds=globalThis.L.latLngBounds([]);
  const flush=()=>{if(coords.length>1)globalThis.L.polyline(coords,{color:'#24644d',weight:3}).addTo(pathLayer);coords=[];};
  for(const item of items){
   const point=normalizeFleetPoint({id:selectedId,latestPosition:item},Date.now());
   if(!point){flush();previous=null;continue;}
   bounds.extend([point.latitude,point.longitude]);
   if(item.break||(previous&&item.sourceId!==previous.sourceId)||(previous&&Date.parse(item.measuredAt)-Date.parse(previous.measuredAt)>900000))flush();
   coords.push([point.latitude,point.longitude]);previous=item;
  }
  flush();
  if(fitSelection&&bounds.isValid())map.fitBounds(bounds,{padding:[30,30],maxZoom:14});
 }
 async function select(id,fitSelection=true){
  const trip=trips.find(item=>item.id===id);
  if(!trip||!current())return;
  historyRequest?.abort();
  historyRequest=new AbortController();
  const controller=historyRequest,version=++generation;
  const active=()=>current()&&version===generation&&!controller.signal.aborted;
  selectedId=id;
  pathLayer?.clearLayers();
  renderList();drawMarkers(false);
  detail.hidden=false;
  const point=normalizeFleetPoint(trip,Date.now());
  const expanded=detail.querySelector('details')?.open||false;
  const focused=document.activeElement;
  const focusSummary=detail.contains(focused)&&focused.matches('summary');
  const focusTrip=detail.contains(focused)&&focused.matches('.fleet-trip-link');
  const focusAction=detail.contains(focused)?focused.dataset.fleetAction:null;
  detail.innerHTML=`<div class="fleet-detail-heading"><div><span class="eyebrow">VIAGEM SELECIONADA</span><h3>${esc(id)}</h3></div><button type="button" class="btn text" data-fleet-action="clear">Fechar seleção</button></div><p>${esc(trip.origin||'Origem não informada')} → ${esc(trip.destination||'Destino não informado')}</p><p class="muted">${point?`Última medição em ${date(point.measuredAt)}${point.status==='stale'?' · Posição antiga':''}`:'Sem posição disponível'}</p><a class="fleet-trip-link" href="#viagem/${key(id)}">Abrir acompanhamento da viagem ↗</a><div data-fleet-history role="status">${point?'Consultando o percurso registrado…':'Nenhuma posição disponível para desenhar o percurso.'}</div>`;
  const target=detail.querySelector('[data-fleet-history]');
  const count=document.createElement('p');count.className='muted';count.textContent=`${number(trip.lotCount)} lotes nesta viagem`;target.before(count);
  if(focusAction)detail.querySelector(`[data-fleet-action="${focusAction}"]`)?.focus({preventScroll:true});
  if(focusTrip)detail.querySelector('.fleet-trip-link')?.focus({preventScroll:true});
  if(!point)return;
  const timeout=setTimeout(()=>controller.abort(),15000);
  try{
   const path=`${tripPath(id)}/posicoes?limit=500`;
   let data=await api(path,{signal:controller.signal});
   if(!active())return;
   if(data.total>500)data=await api(`${path}&offset=${data.total-500}`,{signal:controller.signal});
   if(!active())return;
   const items=Array.isArray(data.items)?data.items:[];
   drawHistory(items,fitSelection);
   const text=data.total>items.length?`Percurso com ${number(items.length)} de ${number(data.total)} posições mais recentes. Abra o acompanhamento para consultar o histórico.`:`${number(items.length)} posições registradas nesta consulta.`;
   target.innerHTML=`<p>${esc(text)}</p><details><summary>Ver posições em tabela</summary><div class="table-wrap"><table><thead><tr><th scope="col">Medição</th><th scope="col">Latitude</th><th scope="col">Longitude</th></tr></thead><tbody>${items.filter(item=>normalizeFleetPoint({id,latestPosition:item},Date.now())).map(item=>`<tr><td>${date(item.measuredAt)}</td><td>${esc(item.latitude)}</td><td>${esc(item.longitude)}</td></tr>`).join('')}</tbody></table></div></details>`;
   target.querySelector('details').open=expanded;
   if(focusSummary&&document.activeElement===document.body)target.querySelector('summary').focus({preventScroll:true});
  }catch(error){
   if(!current()||version!==generation)return;
   pathLayer?.clearLayers();
   target.textContent=error.name==='AbortError'?'A consulta do percurso excedeu o tempo. Selecione a viagem para tentar novamente.':error.message;
   if([401,403].includes(error.status)){clearSelection();onAccessError?.(error);}
  }finally{clearTimeout(timeout);}
 }
 function update(items,{complete=true,label='',retainPrevious=false}={}){
  if(!current())return;
  const incoming=Array.isArray(items)?items:[];
  trips=retainPrevious?[...new Map([...trips,...incoming].map(trip=>[trip.id,trip])).values()]:incoming;
  coverage=label;
  updateError='';
  if(selectedId&&!trips.some(trip=>trip.id===selectedId)){
   clearSelection();coverage='A viagem selecionada deixou o acompanhamento disponível. '+label;
  }
  renderList();drawMarkers(complete);
  if(!trips.length)container.hidden=true;
  else if(map)container.hidden=false;
  if(selectedId)select(selectedId,false);
 }
 function click(event){
  const row=event.target.closest('[data-select-trip]');
  if(row){select(row.dataset.selectTrip);return;}
  const action=event.target.closest('[data-fleet-action]')?.dataset.fleetAction;
  if(action==='clear')clearSelection();
  if(action==='fit')fit();
  if(action==='retry-map'){tileFailed=false;if(ensureMap()){base.redraw();drawMarkers(true);}message();}
 }
 root.addEventListener('click',click);
 return {update,select,fail(messageText){updateError=messageText;message();},destroy(){disposed=true;generation++;historyRequest?.abort();root.removeEventListener('click',click);map?.stop();map?.remove();markers.clear();list.replaceChildren();detail.replaceChildren();detail.hidden=true;container.hidden=true;}};
}
