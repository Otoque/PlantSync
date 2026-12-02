import {api, key} from './produto-api.js';
import {date, esc, number, table} from './produto-texto.js';
import {drawMap, drawReadings, readingsTable} from './produto-monitor.js';
import {publicPager} from './publico-paginacao.js';

const title = document.getElementById('titulo');
const status = document.getElementById('estado');
const summary = document.getElementById('resumo');
const details = document.getElementById('dados');
const sealElement = document.getElementById('selo');
const report = document.getElementById('laudo');
const phases = ['Preparação','Aguardando despacho','Em trânsito','Recebido'];
let cleanups = [];
let readingOffset = 0;
let routeOffset = 0;
let loading = false;
let privatePath;

function row(label,value) {
  if (value == null || value === '') return;
  const dt = document.createElement('dt');
  const dd = document.createElement('dd');
  dt.textContent = label;
  dd.textContent = value;
  details.append(dt,dd);
}

function showSummary(lot,isReport) {
  details.replaceChildren();
  sealElement.hidden = true;
  sealElement.className = 'section-space';
  title.textContent = isReport ? `Laudo · ${lot.fruit}` : lot.fruit;
  row('Lote',lot.id);
  row('Produzido por',lot.producer);
  row('Origem',lot.origin);
  if (!isReport) {
    row('Situação',phases[lot.phase]);
    row('Última temperatura',lot.temperature == null ? 'Sem medição' : `${number(lot.temperature)} °C`);
    row('Umidade',lot.humidity == null ? 'Sem medição' : `${number(lot.humidity)}%`);
    row('Faixa esperada',lot.range?.length===2 ? `${lot.range.map(number).join(' a ')} °C` : 'Não informada');
    row('Última medição',lot.latestAt ? date(lot.latestAt) : 'Nenhuma medição registrada');
    const labels = {atualizado:'Atualizado',desatualizado:'Desatualizado',sem_sensor:'Sem sensor',aguardando_leitura:'Aguardando medição',sem_leituras_no_lote:'Sem medições no lote',encerrado:'Acompanhamento encerrado'};
    row('Monitoramento',[labels[lot.monitoring?.state],lot.monitoring?.message].filter(Boolean).join(' · ') || 'Sem avaliação disponível');
  }
  if (isReport && lot.revision) row('Emissão da revisão',date(lot.revision.issuedAt));
  if (lot.seal?.elegivel === true) {
    sealElement.textContent = lot.seal.titulo || 'Selo de conservação';
    sealElement.className = 'tag green section-space';
    sealElement.hidden = false;
  } else if (lot.seal?.motivo) {
    sealElement.textContent = lot.seal.motivo;
    sealElement.hidden = false;
  }
  summary.hidden = false;
}

function showReport(lot,isReport) {
  document.getElementById('publico').classList.add('report-page');
  const analysis = lot.analysis || {};
  const readings = Array.isArray(lot.readings) ? lot.readings : [];
  const events = isReport && Array.isArray(lot.events) ? lot.events : [];
  const risk = analysis.amostras && analysis.nivel
    ? `<p>Nível de exposição térmica calculado: <strong>${esc(analysis.nivel.replaceAll('_',' ').toLocaleLowerCase('pt-BR'))}</strong></p>`
    : '<p>Aguardando medições para calcular a conservação.</p>';
  const extrema = analysis.amostras ? `<p>Histórico completo: ${number(analysis.amostras)} medições · Mínima ${number(analysis.temp_min_c)} °C · Máxima ${number(analysis.temp_max_c)} °C</p><p>Calor acima da faixa: <strong>${number(analysis.graus_hora_acima)} °C·h</strong> · Frio abaixo da faixa: <strong>${number(analysis.graus_hora_abaixo)} °C·h</strong></p>` : '';
  const recommendation = lot.seal?.elegivel === true && analysis.recomendacao ? `<p>${esc(analysis.recomendacao)}</p>` : '';
  const pager = isReport
    ? (lot.readingCount > readings.length ? `<p>Exibindo ${readings.length} de ${lot.readingCount} medições nesta revisão.</p>` : '')
    : publicPager({offset:lot.readingOffset,limit:lot.readingLimit,total:lot.readingCount,count:readings.length},'readings');
  report.innerHTML = `${isReport ? '' : '<div class="actions section-space"><button type="button" class="btn" data-public-refresh>Atualizar dados</button></div>'}<section class="section-space"><h2>Conservação da carga</h2>${risk}${extrema}${recommendation}</section>
    <section class="section-space"><h2>Gráfico · recorte consultado</h2>${pager}<div id="readings-chart" class="section-space"></div></section>
    <section class="section-space">${isReport ? `<h2>Medições deste recorte</h2>${readingsTable(readings,lot)}` : `<details><summary>Medições deste recorte · ver tabela</summary>${readingsTable(readings,lot,true)}</details>`}</section>`;
  report.hidden = false;
  if (isReport) {
    report.insertAdjacentHTML('beforeend',`<section class="section-space"><h2>Histórico</h2>${events.length ? `<ol class="timeline">${events.map(event=>`<li><time>${date(event.efetivo_em)}</time><strong>${esc(String(event.tipo || '').replaceAll('_',' '))}</strong><p>${esc([event.autor,event.empresa,event.motivo].filter(Boolean).join(' · '))}</p></li>`).join('')}</ol>` : '<p>Nenhum evento registrado.</p>'}</section>`);
  } else {
    const stages = Array.isArray(analysis.etapas) ? analysis.etapas : [];
    if (stages.length) report.insertAdjacentHTML('beforeend',`<section class="section-space"><h2>Conservação por etapa</h2>${table(['Etapa','Medições','Calor (°C·h)','Frio (°C·h)'],stages.map(stage=>`<tr><td>${esc(phases[stage.fase] || '—')}</td><td>${number(stage.amostras)}</td><td>${number(stage.graus_hora_acima)}</td><td>${number(stage.graus_hora_abaixo)}</td></tr>`))}</section>`);
    const gaps = Array.isArray(analysis.lacunas) ? analysis.lacunas : [];
    if (gaps.length) report.insertAdjacentHTML('beforeend',`<section class="section-space"><details><summary>Períodos sem cobertura contínua · ${number(analysis.detailCounts?.lacunas ?? gaps.length)}</summary><p>Exibindo ${gaps.length} de ${number(analysis.detailCounts?.lacunas ?? gaps.length)} períodos.</p>${table(['Etapa','De','Até'],gaps.map(gap=>`<tr><td>${esc(phases[gap.fase] || '—')}</td><td>${date(gap.inicio)}</td><td>${date(gap.fim)}</td></tr>`))}</details></section>`);
    const route = lot.route || {};
    const points = route.available && Array.isArray(route.items) ? route.items : [];
    report.insertAdjacentHTML('beforeend',`<section class="section-space" id="public-route"><h2>Percurso do lote</h2><p>${esc(route.message || 'Nenhum percurso registrado para este lote.')}</p>${points.length ? '<div id="route-map" class="map" aria-label="Percurso concluído deste lote"></div><p id="map-state" role="status" class="map-key"></p>' : ''}${route.available ? publicPager({offset:route.offset,limit:route.limit,total:route.total,count:points.length},'route') : ''}${points.length ? table(['Horário','Latitude','Longitude','Precisão'],points.map(point=>`<tr><td>${date(point.measuredAt)}</td><td>${esc(point.latitude)}</td><td>${esc(point.longitude)}</td><td>${number(point.accuracy)} m</td></tr>`)) : ''}</section>`);
    if (points.length) cleanups.push(drawMap({},route,null,false,true));
  }
  cleanups.push(drawReadings(readings,events,lot,{publicView:!isReport}));
}

async function open(nextReading=0,nextRoute=0) {
  if (loading) return;
  loading = true;
  const previousButtons = [...report.querySelectorAll('[data-public-page],[data-public-refresh]')].map(button=>[button,button.disabled]);
  previousButtons.forEach(([button])=>{button.disabled=true;});
  report.setAttribute('aria-busy','true');
  status.hidden = false;
  status.textContent = 'Consultando…';
  try {
    const url = new URL(location.href);
    if (url.hash.startsWith('#laudo/')) {
      privatePath = `/laudos/${key(decodeURIComponent(url.hash.slice(7)))}`;
      url.hash = '';
      history.replaceState(null,'',url);
    }
    const code = url.searchParams.get('codigo');
    if (!privatePath && !code) throw new Error('Use o código QR da etiqueta para consultar o lote.');
    const query = new URLSearchParams({offset:nextReading,limit:100,route_offset:nextRoute,route_limit:100});
    const lot = await api(privatePath || `/publico/${key(code)}?${query}`,{anonymous:true});
    cleanups.forEach(cleanup=>cleanup?.());
    cleanups = [];
    showSummary(lot,Boolean(privatePath));
    showReport(lot,Boolean(privatePath));
    readingOffset = nextReading;
    routeOffset = nextRoute;
    status.hidden = true;
  } catch (error) {
    status.textContent = error.message;
    previousButtons.forEach(([button,disabled])=>{button.disabled=disabled;});
  } finally {
    report.removeAttribute('aria-busy');
    loading = false;
  }
}

report.addEventListener('click',event=>{
  if (event.target.closest('[data-public-refresh]')) { open(readingOffset,routeOffset); return; }
  const button = event.target.closest('[data-public-page]');
  if (!button || button.disabled || privatePath) return;
  const offset = Number(button.dataset.offset);
  if (!Number.isSafeInteger(offset) || offset<0) return;
  open(button.dataset.publicPage==='readings' ? offset : readingOffset,
       button.dataset.publicPage==='route' ? offset : routeOffset);
});

open();
