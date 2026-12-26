 'use client';
import {useEffect,useRef,useState} from 'react';
import type {Evidence} from '../../lib/evidence-context';
import {api} from '../../lib/api';
import CopyCommand from './CopyCommand';
export default function EvidenceDrawer({evidence,close}:{evidence:Evidence|null;close:()=>void}) {
 const dialog=useRef<HTMLDialogElement>(null); const [artifact,setArtifact]=useState<unknown>(null); const [error,setError]=useState('');
 useEffect(()=>{if(!evidence)return;const trigger=document.activeElement as HTMLElement|null;const node=dialog.current;node?.showModal();return()=>{node?.close();trigger?.focus();};},[evidence]);
 if(!evidence)return null;
 const refs=[...new Set(evidence.references ?? [])];
 return <dialog ref={dialog} className="drawer" aria-label={evidence.title} onCancel={event=>{event.preventDefault();close();}} onClick={event=>{if(event.target===dialog.current)close();}}><div className="drawer-content"><header><h2>{evidence.title}</h2><button aria-label="Close evidence" onClick={close}>Close</button></header><h3>Why</h3><p>{evidence.why}</p><h3>Evidence</h3>{refs.length?refs.map(ref=><div key={ref}><code>{ref}</code>{/^artifact:[a-f0-9]{64}$/.test(ref) && evidence.runId?<button onClick={()=>{setArtifact(null);setError('');api(`/runs/${encodeURIComponent(evidence.runId!)}/artifacts/${ref.slice(9)}`).then(r=>setArtifact(r.data)).catch(e=>setError(String(e)));}}>View artifact</button>:null}</div>):<p>Stored API response shown below. Event reference unavailable for this observation.</p>}<details><summary>Stored observation</summary><pre>{JSON.stringify(evidence.value,null,2)}</pre></details>{error?<p role="alert">{error}</p>:null}{artifact!==null?<details open><summary>Artifact content</summary><pre>{JSON.stringify(artifact,null,2)}</pre></details>:null}<h3>Formula</h3><p>{evidence.formula ?? 'Stored value; no formula is applied by the dashboard.'}</p><h3>Copy</h3>{evidence.functionId && evidence.runDirectory?<CopyCommand text={`.venv/bin/python -m testforge.cli explain ${shellQuote(evidence.functionId)} --run ${shellQuote(evidence.runDirectory)}`}/>:<p>Copy command unavailable: a function ID and its local run directory are required for CLI explain.</p>}</div></dialog>;
}

function shellQuote(value:string){return "'"+value.replaceAll("'", "'\"'\"'")+"'";}
