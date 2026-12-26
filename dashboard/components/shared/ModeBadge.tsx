import Value from './Value';
export default function ModeBadge({mode}:{mode:unknown}){return <span className="pill info"><Value label="Run mode" value={mode}>{mode==='replay'?'Replay':mode==='live-record'?'Live, proof of concept':'Not measured'}</Value></span>;}
