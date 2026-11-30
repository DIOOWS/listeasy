'use strict';
(() => {
 let activeDialog=null, openerId=null;
 const busy=dialog=>!!dialog.querySelector('form[data-sending="true"]');
 function open(dialog,opener){
  if(!dialog||dialog.open)return;
  activeDialog=dialog;openerId=opener?.id||null;
  dialog.showModal();
 }
 function close(dialog){if(dialog&&!busy(dialog))dialog.close();}
 document.addEventListener('click',event=>{
  const opener=event.target.closest('[data-open-service]');
  if(opener){event.preventDefault();open(document.getElementById(opener.dataset.openService),opener);return;}
  const closer=event.target.closest('[data-close-service]');
  if(closer){event.preventDefault();close(closer.closest('[data-service-modal]'));return;}
  const dialog=event.target;
  if(dialog.matches?.('dialog[data-service-modal]')&&dialog.open){
   const box=dialog.getBoundingClientRect();
   if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)close(dialog);
  }
 });
 document.addEventListener('cancel',event=>{if(event.target.matches?.('[data-service-modal]')&&busy(event.target))event.preventDefault();},true);
 function synchronize(){
  // The AJAX renderer replaces main after saving. Removed dialogs are already
  // closed by the browser; return focus to the corresponding fresh button.
  if(activeDialog&&!activeDialog.isConnected){
   if(openerId)document.getElementById(openerId)?.focus({preventScroll:true});
   activeDialog=null;openerId=null;
  }
  const error=[...document.querySelectorAll('[data-service-modal]')].find(dialog=>!dialog.open&&dialog.querySelector('.error-text'));
  if(error&&!document.querySelector('dialog[open]'))open(error);
 }
 new MutationObserver(synchronize).observe(document.body,{childList:true,subtree:true});
 synchronize();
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
