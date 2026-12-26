import {statusLabel} from '../../lib/status';
import Value from './Value';
import type {Evidence} from '../../lib/evidence-context';
export default function StatusPill({code,evidence}:{code:string;evidence?:Partial<Evidence>}){const label=statusLabel(code);return <span className={`pill ${label.tone}`} title={code}><Value label="Stored status" value={code} {...evidence}>{label.word}</Value></span>;}
