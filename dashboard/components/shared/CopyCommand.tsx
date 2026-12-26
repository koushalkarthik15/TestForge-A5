 'use client';
import {useState} from 'react';
export default function CopyCommand({text,label='Copy',showText=true}:{text:string;label?:string;showText?:boolean}) {const [message,setMessage]=useState(''); return <>{showText?<code>{text}</code>:null}<button onClick={()=>{navigator.clipboard.writeText(text).then(()=>setMessage('Copied')).catch(()=>setMessage('Copy unavailable. Select the text.'));}}>{label}</button><span role="status">{message}</span></>;}
