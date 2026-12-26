import {createContext, useContext} from 'react';
export type Evidence={title:string; why:string; value:unknown; references?:string[]; formula?:string; functionId?:string; runDirectory?:string; runId?:string};
export const EvidenceContext=createContext<(e:Evidence)=>void>(()=>{});
export const useEvidence=()=>useContext(EvidenceContext);

export const RunDirectoryContext=createContext<string|undefined>(undefined);
