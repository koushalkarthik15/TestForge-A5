export type Row=Record<string,unknown>;
export const obj=(v:unknown):Row=>v && typeof v==='object' && !Array.isArray(v)?v as Row:{};
export const list=(v:unknown):Row[]=>Array.isArray(v)?v.filter(x=>x && typeof x==='object' && !Array.isArray(x)) as Row[]:[];
export const str=(v:unknown)=>typeof v==='string'?v:'';
export const number=(v:unknown)=>typeof v==='number' && Number.isFinite(v)?v:null;
export const display=(v:unknown)=>v===null || v===undefined?'Not measured':typeof v==='boolean'?(v?'Yes':'No'):typeof v==='object'?'Stored evidence':String(v);
export const percent=(v:unknown)=>number(v)===null?'Not measured':`${(Number(v)*100).toFixed(1)}%`;
export const stages=['Find risk','Choose','Write tests','Check tests','Explain failures','Fix tests','Test strength','Result'];
export const replayScope='Replayed from recorded responses. Mutation scores are measured on the selected tests only. They are a proxy, not proof that the code is correct.';

export function fieldDisplay(key:string,value:unknown){if(number(value)===null)return display(value);if(/^(risk|raw_score|adjusted_score|raw_score_delta|adjusted_score_delta)$/.test(key))return Number(value).toFixed(2);if(/(_rate|_share)$/.test(key))return percent(value);return display(value);}
