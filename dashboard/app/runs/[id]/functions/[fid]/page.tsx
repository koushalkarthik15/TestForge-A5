import {Suspense} from 'react';
import Dashboard from '../../../../../components/Dashboard';
export default async function FunctionPage({params}:{params:Promise<{id:string;fid:string}>}){const {id,fid}=await params;return <Suspense fallback={<p>Loading stored evidence</p>}><Dashboard runId={id} functionId={fid.includes('::')?fid:decodeURIComponent(fid)}/></Suspense>;}
