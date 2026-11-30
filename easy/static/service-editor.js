'use strict';
(() => {
 document.addEventListener('click',event=>{
  const button=event.target.closest('[data-indent]');if(!button)return;
  const input=button.closest('[data-activity-editor]')?.querySelector('textarea[name="activities_text"]');if(!input)return;
  const text=input.value,start=input.selectionStart,end=input.selectionEnd;
  const lineStart=start===0?0:text.lastIndexOf('\n',start-1)+1;
  const lineEnd=text.indexOf('\n',end);
  const stop=lineEnd<0?text.length:lineEnd;
  const out=button.dataset.indent==='out';
  const value=text.slice(lineStart,stop).split('\n').map(line=>out?line.replace(/^(?: {1,4}|\t)/,''):'    '+line).join('\n');
  input.focus();input.setRangeText(value,lineStart,stop,'select');input.dispatchEvent(new Event('input',{bubbles:true}));
 });
})();
