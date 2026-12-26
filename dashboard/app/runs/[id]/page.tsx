import {Suspense} from 'react';
import Dashboard from '../../../components/Dashboard';
export default async function RunPage({params}:{params:Promise<{id:string}>}){const {id}=await params;return <Suspense fallback={<p>Loading stored evidence</p>}><Dashboard key={id} runId={id}/></Suspense>;}
