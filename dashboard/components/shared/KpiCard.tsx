'use client';
import {useContext} from 'react';
import {useEvidence,RunDirectoryContext,type Evidence} from '../../lib/evidence-context';
import {display} from '../../lib/data';
export default function KpiCard({label,value,sub,evidence,meterValue,meterTarget}:{label:string;value:unknown;sub:string;evidence?:Partial<Evidence>;meterValue?:number;meterTarget?:number}){
 const open=useEvidence();const directory=useContext(RunDirectoryContext);
 return <button className={`kpi ${value===null || value===undefined?'missing':''}`} data-evidence-value onClick={()=>open({title:label,why:'This value is recorded in the stored function or run observations.',value,runDirectory:directory,...evidence})}><span className="kpi-label">{label}</span><span className="kpi-value" title={display(value)}>{display(value)}</span><span className="muted">{sub}</span>{meterValue!==undefined?<meter aria-label={`${label} on selected tests`} value={meterValue} max={meterTarget && meterTarget>0?meterTarget:1}/>:null}</button>;
}
