import Value from './Value';
import StatusPill from './StatusPill';
import {str,type Row} from '../../lib/data';
import type {Evidence} from '../../lib/evidence-context';
export default function StageStep({name,index,sentence,evidence,stage}:{name:string;index:number;sentence:string;evidence:Evidence;stage?:Row}){return <li className="stage"><span className="stage-dot" aria-hidden="true">{index}</span><div><h3 data-stage-name>{name}</h3><StatusPill code={str(stage?.status) || 'unavailable'} evidence={{...evidence,value:stage ?? evidence.value,why:str(stage?.reason) || 'Backend stage projection derived from stored evidence.'}}/>{stage?.reason?<small className="muted">{str(stage.reason)}</small>:!stage?<small className="muted">Stage projection was not recorded by a supported API.</small>:null}<p><Value label={`${name} sentence`} {...evidence}>{sentence}</Value></p><Value label={name} {...evidence}>See {name.toLowerCase()}</Value></div></li>;}
