'use client';
import {useState} from 'react';
import {api} from '../../lib/api';
import {obj,str,type Row} from '../../lib/data';
import Value from './Value';

export default function AcceptedOutput({runId,functions}:{runId:string;functions:Row[]}) {
 const [message,setMessage]=useState('');const [loading,setLoading]=useState(false);
 const paths=functions.flatMap(state=>listPaths(state.accepted_tests));
 async function download(){
  setLoading(true);setMessage('');
  try {
   const response=await api(`/runs/${encodeURIComponent(runId)}/patch`);
   if(!response.available || typeof response.data!=='string')throw new Error('unavailable: accepted patch was not recorded.');
   if(response.data.length===0){setMessage('No accepted test changes are recorded in this patch.');return;}
   const url=URL.createObjectURL(new Blob([response.data],{type:'text/x-diff;charset=utf-8'}));
   const link=document.createElement('a');link.href=url;link.download=`testforge-${runId}.patch`;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  } catch(error){setMessage(String(error));}finally{setLoading(false);}
 }
 return <section className="card"><h2>Accepted tests</h2><p>Stored accepted test paths for this run. Candidate diffs and model suggestions are separate; target source changes are not applied.</p>{paths.length?<ul>{paths.map((path,index)=><li key={`${path}:${index}`}><Value label="Accepted test path" value={path} runId={runId}/></li>)}</ul>:<p>{(functions.length===0 || functions.some(state=>!Array.isArray(state.accepted_tests)))?'unavailable: accepted test paths were not recorded for every function.':'No tests were accepted in this stored run.'}</p>}<button onClick={download} disabled={loading}>{loading?'Loading accepted patch…':'Download accepted patch'}</button>{message?<p role="status">{message}</p>:null}</section>;
}
function listPaths(value:unknown):string[]{return Array.isArray(value)?value.map(item=>typeof item==='string'?item:str(obj(item).path)).filter(Boolean):[];}
