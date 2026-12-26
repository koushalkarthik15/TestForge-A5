/** Parse display gutters only; this never edits or executes code. */
export function diffRows(diff:string){let old=0,current=0;return diff.split('\n').map(line=>{
 const hunk=/^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(line);
 if(hunk){old=Number(hunk[1]);current=Number(hunk[2]);return {line,type:'hunk',old:null,current:null};}
 if(line.startsWith('---') || line.startsWith('+++') || line.startsWith('diff '))return {line,type:'header',old:null,current:null};
 const type=line.startsWith('+')?'add':line.startsWith('-')?'del':'context';
 return {line,type,old:type==='add'?null:old++,current:type==='del'?null:current++};
});}
