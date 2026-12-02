import {post, session, tripPath} from './produto-api.js';

const minimumInterval = 5000;
let watch;
let closing;
let starting;
export let activeTracking;

function change() { window.dispatchEvent(new Event('plantsync:rastreio')); }

function signedInWith(track) {
  return track.companyId === session?.companyId && track.token === session?.token;
}

function localStop() {
  if (watch != null) navigator.geolocation.clearWatch(watch);
  watch = undefined;
  if (activeTracking) activeTracking.pendingPosition = undefined;
}

export function dropTracking() {
  localStop();
  activeTracking = undefined;
  change();
}

export function closeTracking(reason='Rastreio encerrado pelo operador.') {
  if (starting) return starting.catch(() => {}).then(() => closeTracking(reason));
  if (closing) return closing;
  const track = activeTracking;
  if (!track) return Promise.resolve();
  localStop();
  track.status = 'Encerrando a fonte…';
  change();
  closing = (async () => {
    try {
      await track.sending;
      if (signedInWith(track)) await post(`${tripPath(track.id)}/rastreio/encerrar`,{reason});
      dropTracking();
    } catch (error) {
      if (activeTracking === track) {
        track.status = `Coleta pausada. ${error.message} Tente encerrar a fonte novamente.`;
        change();
      }
      throw error;
    } finally { closing = undefined; }
  })();
  return closing;
}

export function startTracking(trip) {
  if (starting) return starting;
  const trackedSession = session;
  starting = (async () => {
    if (activeTracking) throw new Error('Encerre a coleta em andamento para iniciar outro rastreio.');
    if (!window.isSecureContext || !navigator.geolocation) throw new Error('Abra o PlantSync por HTTPS para usar a localização do celular.');
    const permission = await navigator.permissions?.query({name:'geolocation'}).catch(() => null);
    if (permission?.state === 'denied') throw new Error('A localização foi bloqueada. Autorize o acesso nas configurações do navegador.');
    if (trackedSession !== session) return;
    const updated = await post(`${tripPath(trip.id)}/rastreio/iniciar`,{source:'celular',version:trip.version});
    if (trackedSession !== session) return;
    const track = activeTracking = {id:trip.id,companyId:session.companyId,token:session.token,startedAt:Date.parse(updated.tracking?.startedAt),status:'Aguardando localização do celular.'};
    change();
    try {
      watch = navigator.geolocation.watchPosition(position=>sendPosition(track,position), error=>trackingError(track,error), {enableHighAccuracy:true,maximumAge:0,timeout:15000});
    } catch {
      localStop();
      try {
        await post(`${tripPath(track.id)}/rastreio/encerrar`,{reason:'Não foi possível iniciar a localização no navegador.'});
        if (activeTracking === track) dropTracking();
      } catch {
        if (activeTracking === track) {
          track.status = 'Coleta não iniciada. Encerre a fonte para tentar novamente.';
          change();
        }
      }
      throw new Error('Não foi possível iniciar a localização. Confira a permissão de GPS do navegador.');
    }
  })().finally(() => { starting = undefined; });
  return starting;
}

function sendPosition(track, position) {
  if (activeTracking !== track || !signedInWith(track) || closing || track.sending) return;
  if (position.timestamp < track.startedAt) {
    track.status = 'Aguardando uma medição posterior ao início do rastreio.';
    if (!track.requestedFreshPosition) {
      track.requestedFreshPosition = true;
      setTimeout(() => {
        if (activeTracking === track && watch != null && !track.lastSent) {
          navigator.geolocation.getCurrentPosition(value=>sendPosition(track,value),error=>trackingError(track,error),{maximumAge:0,timeout:10000});
        }
      },1000);
    }
    change();
    return;
  }
  if (position.timestamp <= (track.lastMeasured || 0)) return;
  if (track.lastSent && position.timestamp - track.lastSent < minimumInterval) return;
  track.lastMeasured = position.timestamp;
  const {latitude,longitude,accuracy} = position.coords;
  track.pendingPosition = {timestamp:position.timestamp,payload:{
    entryId:globalThis.crypto.randomUUID(),latitude,longitude,accuracy,
    measuredAt:new Date(position.timestamp).toISOString(),source:'celular',
  }};
  retryPosition();
}

export function retryPosition() {
  const track = activeTracking;
  if (!track || !signedInWith(track) || closing || !track.pendingPosition) return;
  if (track.sending) return track.sending;
  const pending = track.pendingPosition;
  if (navigator.onLine === false) {
    track.status = 'Sem conexão. Última posição aguardando envio.';
    change();
    return;
  }
  track.status = 'Enviando posição do celular…';
  change();
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(),15000);
  track.sending = post(`${tripPath(track.id)}/posicoes`,pending.payload,{signal:controller.signal})
    .then(() => {
      if (activeTracking !== track || !signedInWith(track)) return;
      track.lastSent = pending.timestamp;
      if (track.pendingPosition === pending) track.pendingPosition = undefined;
      track.status = document.hidden ? 'Coleta em segundo plano pode ser suspensa.' : 'Rastreio ativo.';
      window.dispatchEvent(new CustomEvent('plantsync:posicao-enviada',{detail:track.id}));
    })
    .catch(error => {
      if (activeTracking !== track || !signedInWith(track)) return;
      const message = error.name === 'AbortError' ? 'O envio demorou mais que o esperado.' : error.message;
      track.status = `${message} Última posição aguardando envio.`;
    })
    .finally(() => {
      clearTimeout(timeout);
      track.sending = undefined;
      if (activeTracking === track) change();
    });
  return track.sending;
}

window.addEventListener('online',()=>retryPosition());

function trackingError(track,error) {
  if (activeTracking !== track || closing) return;
  if (error.code === 1) {
    const message = 'Localização bloqueada no navegador.';
    closeTracking(message).then(() => window.dispatchEvent(new CustomEvent('plantsync:erro-rastreio',{detail:message}))).catch(() => {});
    return;
  }
  track.status = error.code === 3 ? 'Tempo esgotado ao buscar localização. Aguardando outra posição.' : 'Localização do celular indisponível.';
  change();
}

document.addEventListener('visibilitychange', () => {
  if (!activeTracking || closing || watch == null) return;
  activeTracking.status = document.hidden ? 'Coleta em segundo plano pode ser suspensa.' : 'Aguardando nova posição do celular.';
  change();
});

window.addEventListener('pagehide', () => {
  const track = activeTracking;
  if (!track) return;
  dropTracking();
  if (signedInWith(track)) post(`${tripPath(track.id)}/rastreio/encerrar`,{reason:'Painel fechado.'},{keepalive:true}).catch(() => {});
});
