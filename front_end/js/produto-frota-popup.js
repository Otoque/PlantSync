import {date} from './produto-texto.js';

export function createFleetPopup(trip,onSelect){
 const container=document.createElement('section');
 container.className='fleet-popup';
 const title=document.createElement('h3');title.textContent=trip.id;container.append(title);
 for(const [field,label] of [['vehicle','Veículo'],['origin','Origem'],['destination','Destino']]){
  if(typeof trip[field]!=='string'||!trip[field])continue;
  const text=document.createElement('p');text.textContent=`${label}: ${trip[field]}`;container.append(text);
 }
 const timestamp=document.createElement('p');
 timestamp.textContent=trip.latestPosition?.measuredAt?`Última medição em ${date(trip.latestPosition.measuredAt)}`:'Sem posição disponível';
 container.append(timestamp);
 const button=document.createElement('button');button.type='button';button.className='btn';button.textContent='Acompanhar viagem';
 button.disabled=typeof trip.id!=='string'||!trip.id.trim()||typeof onSelect!=='function';
 button.addEventListener('click',()=>{if(!button.disabled)onSelect(trip.id);});container.append(button);
 return container;
}
