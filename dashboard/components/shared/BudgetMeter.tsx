import Value from './Value';
import {number} from '../../lib/data';
export default function BudgetMeter({label,used,limit}:{label:string;used:unknown;limit:unknown}){return <div className="budget"><span>{label}: </span><Value label={`${label} used`} value={used}/> of {number(limit)===null?'No limit set':<Value label={`${label} limit`} value={limit}/>} {number(used)!==null && number(limit)!==null && Number(limit)>0?<meter aria-label={label} value={Number(used)} max={Number(limit)}/>:null}</div>;}
