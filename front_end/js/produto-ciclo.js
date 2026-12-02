import {esc,number,date} from './produto-texto.js';
import {icon} from './produto-icones.js';

const stages=[['preparacao','Preparação','Organizar e conferir','preparacao'],['despacho','Aguardando despacho','Prontos para sair','conferencia'],['transito','Em trânsito','Viagens em andamento','transito'],['recebido','Recebidos','Ciclo concluído','recebido']];

export function renderCycle(summary){
 const phases=summary?.phases,period=summary?.period;
 const counts=stages.map(([name])=>phases?.[name]);
 const valid=counts.every(value=>Number.isInteger(value)&&value>=0)&&summary.activeTotal===counts.slice(0,3).reduce((sum,value)=>sum+value,0)&&summary.cycleTotal===counts.reduce((sum,value)=>sum+value,0);
 if(!valid||!period?.receivedFrom||!period?.receivedUntil)return '<p role="status" data-cycle-error>Resumo indisponível.</p>';
 return `<div class="operation-cycle"><div class="cycle-heading"><div class="cycle-total"><strong>${number(summary.cycleTotal)}</strong><span>lotes na operação<small aria-describedby="cycle-period">${number(summary.activeTotal)} ativos agora · ${number(counts[3])} recebidos hoje</small></span></div></div><p class="sr-only" id="cycle-period">Recebimentos de ${date(period.receivedFrom)} até ${date(period.receivedUntil)}, sem incluir o horário final. Fuso ${esc(period.timeZone)}.</p><ol class="cycle-stages" aria-label="Distribuição dos lotes por fase">${stages.map(([name,label,help,symbol],index)=>{
  const query=new URLSearchParams({fase:index});
  if(index===3){query.set('recebido_desde',period.receivedFrom);query.set('recebido_ate',period.receivedUntil);}
  return `<li><a class="stage-link" href="#lotes?${esc(query.toString())}" aria-label="${esc(label)}: ${number(phases[name])} lotes"><span class="stage-number">${number(phases[name])}</span><span class="stage-track"><i>${icon(symbol)}</i></span><strong>${label}</strong><small>${help}</small></a></li>`;
 }).join('')}</ol><div class="cycle-caption"><span>Escolha uma etapa para ver seus lotes.</span><a href="#lotes">Ver fluxo ${icon('seta')}</a></div></div>`;
}
