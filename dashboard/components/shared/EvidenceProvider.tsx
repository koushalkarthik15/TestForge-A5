 'use client';
import {useState, type ReactNode} from 'react';
import {EvidenceContext, type Evidence} from '../../lib/evidence-context';
import EvidenceDrawer from './EvidenceDrawer';
export default function EvidenceProvider({children}:{children:ReactNode}) {
 const [evidence,setEvidence]=useState<Evidence|null>(null);
 return <EvidenceContext.Provider value={setEvidence}>{children}<EvidenceDrawer key={evidence?.title ?? 'closed'} evidence={evidence} close={()=>setEvidence(null)}/></EvidenceContext.Provider>;
}
