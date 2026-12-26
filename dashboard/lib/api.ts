export type Envelope = {schema_v:1; run_id:string|null; run_directory?:string|null; available:boolean; data:unknown; error:{code:string; message:string}|null};
export async function api(path:string, options?:RequestInit):Promise<Envelope> {
  let response:Response;
  try {response=await fetch(`/api${path}`,{cache:'no-store',...options});}
  catch (cause) {if (cause instanceof DOMException && cause.name === 'AbortError') throw cause; throw new Error(`Connection error at /api${path}. Check the configured local API port.`);}
  let value:unknown;
  try {value=await response.json();} catch {throw new Error(`HTTP ${response.status} /api${path}: response is not JSON.`);}
  const record=value as Partial<Envelope> | null;
  if (!record || record.schema_v !== 1) throw new Error(`Stored schema ${record?.schema_v ?? 'unavailable'} is not supported by this dashboard.`);
  if (typeof record.available !== 'boolean' || !('data' in record)) throw new Error(`Invalid API envelope at /api${path}.`);
  if (!response.ok) throw new Error(`HTTP ${response.status} /api${path}: ${record.error?.message ?? 'Request failed.'}`);
  return record as Envelope;
}
