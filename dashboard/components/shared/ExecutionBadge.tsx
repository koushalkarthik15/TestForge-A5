import Value from './Value';
export default function ExecutionBadge({mode}:{mode:unknown}){return <span className="pill neu"><Value label="Execution environment" value={mode}>{mode==='docker isolated'?'Docker isolated':typeof mode==='string' && mode.includes('dev')?'Dev mode, not isolated':'Not measured'}</Value></span>;}
