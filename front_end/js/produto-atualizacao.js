export function rememberFocus(root) {
  const active=document.activeElement;
  if(!root.contains(active))return null;
  const region=active.closest('.sidebar,header.topbar,main');
  const selector=region?.matches('.sidebar')?'.sidebar':region?.matches('header.topbar')?'header.topbar':region?.matches('main')?'main':null;
  const scope=region&&root.contains(region)?region:root;
  const matches=element=>{
    if(active.id)return element.id===active.id;
    if(element.tagName!==active.tagName)return false;
    if(active.hasAttribute('data-catalog-filter'))return element.hasAttribute('data-catalog-filter');
    if(active.matches('a[href]'))return element.getAttribute('href')===active.getAttribute('href');
    return element.textContent===active.textContent&&JSON.stringify(element.dataset)===JSON.stringify(active.dataset);
  };
  const candidates=[scope,...scope.querySelectorAll('a[href],button,summary,input,select,textarea,[tabindex]')].filter(matches);
  return {matches,region:selector,index:candidates.indexOf(active),selection:active.selectionStart==null?null:[active.selectionStart,active.selectionEnd]};
}

export function restoreFocus(root,saved) {
  if(!saved)return;
  const scope=saved.region?(root.matches(saved.region)?root:root.querySelector(saved.region)):root;
  if(!scope)return;
  const target=[scope,...scope.querySelectorAll('a[href],button,summary,input,select,textarea,[tabindex]')].filter(saved.matches)[saved.index];
  target?.focus({preventScroll:true});
  if(saved.selection&&target?.setSelectionRange)target.setSelectionRange(...saved.selection);
}

// Consulta somente de leitura, com um pedido por vez e descarte de respostas antigas.
export function startRefresh({fetchData,accept,onError,isCurrent,paused,interval=15000}) {
  let stopped=false, timer, pending;
  const schedule=()=>{if(!stopped)timer=setTimeout(tick,interval);};
  const cancel=()=>{pending?.abort();};
  const pauseChanged=()=>{if(paused())cancel();};
  const observer=new MutationObserver(pauseChanged);
  observer.observe(document.getElementById('dialog'),{attributes:true,attributeFilter:['open']});
  document.addEventListener('visibilitychange',pauseChanged);
  async function tick() {
    if(stopped||!isCurrent())return;
    if(paused()){schedule();return;}
    pending=new AbortController();
    const {signal}=pending;
    try {
      const data=await fetchData(signal);
      if(!stopped&&!signal.aborted&&isCurrent()&&!paused())accept(data);
    } catch(error) {
      if(!stopped&&!signal.aborted&&isCurrent()&&!paused()&&error.name!=='AbortError')onError(error);
    } finally {
      pending=undefined;
      schedule();
    }
  }
  schedule();
  return ()=>{
    stopped=true;clearTimeout(timer);cancel();observer.disconnect();
    document.removeEventListener('visibilitychange',pauseChanged);
  };
}
