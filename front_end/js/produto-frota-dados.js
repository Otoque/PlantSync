export function normalizeFleetPoint(trip,nowMs){
 if(typeof trip?.id!=='string'||!trip.id.trim()||!Number.isFinite(nowMs))return null;
 const position=trip.latestPosition;
 if(!position)return null;
 const {latitude,longitude,measuredAt}=position;
 if(typeof latitude!=='number'||typeof longitude!=='number'||!Number.isFinite(latitude)||!Number.isFinite(longitude)||Math.abs(latitude)>90||Math.abs(longitude)>180)return null;
 if(typeof measuredAt!=='string'||!/(?:Z|[+-]\d{2}:\d{2})$/i.test(measuredAt))return null;
 const dateMs=Date.parse(measuredAt);
 if(!Number.isFinite(dateMs)||dateMs>nowMs)return null;
 const ageMs=nowMs-dateMs;
 const accuracy=typeof position.accuracy==='number'&&Number.isFinite(position.accuracy)&&position.accuracy>=0?position.accuracy:null;
 return {id:trip.id,latitude,longitude,measuredAt,ageMs,status:ageMs>900000?'stale':'fresh',accuracy};
}
