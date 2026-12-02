const allowed=new Set(['fase','desvio_atual','despacho_pendente','atencao','recebido_desde','recebido_ate']);
const invalid=()=>({error:'Confira os filtros do endereço. Use “Limpar filtros” para recomeçar.',query:null});

export function parsePanelFilters(search){
 const params=new URLSearchParams(search),query={};
 for(const [name,value] of params){
  if(!allowed.has(name)||Object.hasOwn(query,name))return invalid();
  if(name==='fase'){
   if(!/^[0-3]$/.test(value))return invalid();
   query.fase=Number(value);
  }else if(['desvio_atual','despacho_pendente','atencao'].includes(name)){
   if(value!=='true')return invalid();
   query[name]=true;
  }else{
   if(!/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(value)||!Number.isFinite(Date.parse(value)))return invalid();
   query[name]=value;
  }
 }
 const from=query.recebido_desde,until=query.recebido_ate;
 if(from||until){if(!from||!until||query.fase!==3||Date.parse(until)<=Date.parse(from))return invalid();}
 return {error:null,query};
}
