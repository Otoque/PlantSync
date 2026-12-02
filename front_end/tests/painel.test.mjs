import test from 'node:test';
import assert from 'node:assert/strict';
import {icon} from '../js/produto-icones.js';
import {normalizeFleetPoint} from '../js/produto-frota-dados.js';
import {parsePanelFilters} from '../js/produto-filtros-painel.js';
import {renderCycle} from '../js/produto-ciclo.js';

const now=Date.parse('2026-12-01T15:00:00Z');
const trip=(position={})=>({id:'V-TESTE',latestPosition:{latitude:0,longitude:0,measuredAt:'2026-12-01T15:00:00Z',...position}});

test('ciclo usa objeto de fases, totais reais e período recebido no link',()=>{
 const summary={phases:{preparacao:0,despacho:0,transito:2,recebido:1},activeTotal:2,cycleTotal:3,period:{receivedFrom:'2026-12-01T03:00:00Z',receivedUntil:'2026-12-02T03:00:00Z',timeZone:'America/Sao_Paulo'}};
 const html=renderCycle(summary);
 assert.equal((html.match(/class="stage-link"/g)||[]).length,4);
 assert.ok(html.includes('recebido_desde=2026-12-01T03%3A00%3A00Z'));
 assert.ok(html.includes('>3</strong>'));
 assert.ok(renderCycle({...summary,cycleTotal:99}).includes('Resumo indisponível'));
 assert.ok(renderCycle(null).includes('Resumo indisponível'));
});

test('ícones de etapas distintos, sem propriedades herdadas ou HTML de entrada',()=>{
 const icons=['preparacao','conferencia','transito','recebido'].map(icon);
 assert.equal(new Set(icons).size,4);
 assert.ok(icons.every(svg=>svg.includes('aria-hidden="true"')&&svg.includes('stroke-width="1.7"')));
 for(const name of ['toString','constructor','__proto__','<script>']) assert.equal(icon(name),'');
});

test('coordenadas zero válidas, corte exato de idade e DTO restrito',()=>{
 const point=normalizeFleetPoint(trip({sourceId:88,actor:'privado',receivedAt:'2026-12-01T15:00:00Z'}),now);
 assert.equal(point.latitude,0);assert.equal(point.longitude,0);assert.equal(point.status,'fresh');
 assert.equal(normalizeFleetPoint(trip({measuredAt:'2026-12-01T14:45:00Z'}),now).status,'fresh');
 assert.equal(normalizeFleetPoint(trip({measuredAt:'2026-12-01T14:44:59.999Z'}),now).status,'stale');
 assert.equal('actor' in point,false);assert.equal('sourceId' in point,false);
});

test('posição inválida não vira marcador inventado',()=>{
 for(const latitude of [null,undefined,'0',true,NaN,Infinity,91]) assert.equal(normalizeFleetPoint(trip({latitude}),now),null);
 assert.equal(normalizeFleetPoint(trip({longitude:-181}),now),null);
 for(const measuredAt of ['inválida','2026-12-01T15:00:00','2026-12-01T15:00:01Z']) assert.equal(normalizeFleetPoint(trip({measuredAt}),now),null);
 assert.equal(normalizeFleetPoint({id:'V-X',latestPosition:null},now),null);
 assert.equal(normalizeFleetPoint(trip(),NaN),null);
});

test('filtros recebidos mantêm período e não convertem URL inválida em todas as cargas',()=>{
 const valid=parsePanelFilters('fase=3&recebido_desde=2026-12-01T03%3A00%3A00Z&recebido_ate=2026-12-02T03%3A00%3A00Z');
 assert.equal(valid.error,null);assert.equal(valid.query.fase,3);
 for(const query of ['fase=8','fase=2&fase=3','ator=1','atencao=false','fase=2&recebido_desde=x&recebido_ate=y','fase=3&recebido_desde=2026-12-01T03:00:00Z']){
  const result=parsePanelFilters(query);assert.ok(result.error,query);assert.equal(result.query,null);
 }
 assert.deepEqual(parsePanelFilters('atencao=true').query,{atencao:true});
});
