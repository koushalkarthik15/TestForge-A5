import {test,expect} from '@playwright/test';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {diffRows} from '../lib/diff';
import {verdict} from '../lib/status';
import MutantList from '../components/shared/MutantList';

test('diff gutters advance only on their own side',()=>{
 const rows=diffRows('@@ -3,2 +7,2 @@\n-old\n+new\n context');
 expect(rows[1]).toMatchObject({type:'del',old:3,current:null});
 expect(rows[2]).toMatchObject({type:'add',old:null,current:7});
 expect(rows[3]).toMatchObject({type:'context',old:4,current:8});
});

test('all seven mutant words and classes use the exact mapping',()=>{
 const statuses=['KILLED','SURVIVED','TIMEOUT','NOT_COVERED','SUSPECTED_EQUIVALENT','UNRUN','ERROR'];
 const html=renderToStaticMarkup(createElement(MutantList,{runId:'unit-fixture-only',data:statuses.map((status,index)=>({status,mutant:{mutant_key:String(index),start_line:1,group:'comparison'},diff:'unit fixture'}))}));
 for(const status of statuses)expect(html).toContain(`mutant-${status}`);
 for(const word of ['Caught','Missed','Timed out','Not run by tests','Possibly equivalent','Not run','Error'])expect(html).toContain(word);
 expect(verdict('DONE_PARTIAL','ESCALATE_RETRY_CAP')).toBe('Stopped at the attempt limit before reaching the target.');
 expect(verdict('DONE_PARTIAL','STOP_REPETITION')).toBe('Stopped because repeated candidates did not add new evidence.');
 expect(verdict('DONE_PARTIAL','unknown')).toBeNull();
});
