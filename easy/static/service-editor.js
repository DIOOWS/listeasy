'use strict';
(() => {
 function reindex(editor) {
  const form=editor.closest('form');
  const index=[...document.querySelectorAll('form')].indexOf(form);
  editor.querySelectorAll('[data-activity-row]').forEach((row,i)=>{
   const input=row.querySelector('textarea');
   input.name='activities-'+i;input.id='service-activity-'+index+'-'+i;
   const label=row.querySelector('label');label.htmlFor=input.id;label.textContent='Atividade '+(i+1);
  });
 }
 function indent(input,out) {
  const text=input.value,start=input.selectionStart,end=input.selectionEnd;
  const lineStart=text.lastIndexOf('\n',start-1)+1;
  const lineEnd=text.indexOf('\n',end);
  const stop=lineEnd<0?text.length:lineEnd;
  const value=text.slice(lineStart,stop).split('\n').map(line=>out?line.replace(/^(?: {1,4}|\t)/,''):'    '+line).join('\n');
  input.focus();input.setRangeText(value,lineStart,stop,'select');input.dispatchEvent(new Event('input',{bubbles:true}));
 }
 document.addEventListener('click',event=>{
  const button=event.target.closest('[data-add-activity],[data-remove-activity],[data-indent]');if(!button)return;
  const editor=button.closest('[data-activity-editor]');if(!editor)return;
  if(button.hasAttribute('data-add-activity')){
   const rows=editor.querySelectorAll('[data-activity-row]');if(rows.length>=100)return;
   const row=rows[0].cloneNode(true);row.querySelector('textarea').value='';row.querySelectorAll('.error-text').forEach(e=>e.remove());
   editor.querySelector('[data-activity-list]').append(row);reindex(editor);row.querySelector('textarea').focus();
  }else if(button.hasAttribute('data-remove-activity')){
   const row=button.closest('[data-activity-row]');if(editor.querySelectorAll('[data-activity-row]').length>1)row.remove();else{row.querySelector('textarea').value='';row.querySelector('textarea').dispatchEvent(new Event('input',{bubbles:true}));}reindex(editor);
  }else indent(button.closest('[data-activity-row]').querySelector('textarea'),button.dataset.indent==='out');
 });
 document.addEventListener('submit',event=>event.target.querySelectorAll('[data-activity-editor]').forEach(reindex),true);
})();
