'use strict';
(() => {
 const pages=new Map(), warming=new Set(), photoBatches=new WeakMap(), media=matchMedia('(min-width:701px)');
 let navigation=null, sequence=0, generation=0, saving=false, installation=null, visibleURL=location.href;
 const TTL=15000;
 const authenticated=()=>document.body.classList.contains('authenticated');
 const key=url=>{const u=new URL(url,location.href);return u.pathname+u.search;};
 const formURL=form=>new URL(form.getAttribute('action')||location.href,location.href).href;
 const formMethod=form=>(form.getAttribute('method')||'get').toLowerCase();
 const tabKey=()=> 'easy-os-tab:'+location.pathname;
 const formKey=form=>key(formURL(form))+'|'+formMethod(form)+'|'+(form.elements.namedItem('stage')?.value||'');
 function activate(tab){
  document.querySelectorAll('[data-tab]').forEach(button=>{const active=button===tab;button.classList.toggle('active',active);button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1;});
  document.querySelectorAll('[data-panel]').forEach(panel=>panel.hidden=panel.id!==tab.dataset.tab);
  try{sessionStorage.setItem(tabKey(),tab.dataset.tab);}catch{}
 }
 function previewCover(control){
  const image=document.querySelector('[data-cover-preview]');const file=control?.files?.[0];
  if(!image||!file)return;
  const reader=new FileReader();reader.onload=()=>{if(control.files?.[0]!==file)return;image.src=reader.result;image.hidden=false;const placeholder=document.querySelector('[data-cover-placeholder]');if(placeholder)placeholder.hidden=true;};reader.readAsDataURL(file);
 }
 function initialize(){
  previewCover(document.querySelector('[data-cover-upload]'));
  const tabs=[...document.querySelectorAll('[data-tab]')];
  let saved;try{saved=sessionStorage.getItem(tabKey());}catch{}
  if(tabs.length){const requested=new URL(location.href).searchParams.get('tab');activate(tabs.find(tab=>tab.dataset.tab===(requested||saved))||tabs[0]);}
  document.querySelectorAll('.error-text').forEach(error=>{const panel=error.closest('[data-panel]');const tab=panel&&document.querySelector('[data-tab="'+panel.id+'"]');if(tab)activate(tab);const details=error.closest('details');if(details)details.open=true;});
  document.querySelectorAll('[data-flow-order]').forEach(row=>row.open=media.matches);
  const install=document.getElementById('install-app'),status=document.getElementById('install-status');
  if(install)install.hidden=!installation;
  if(status&&matchMedia('(display-mode: standalone)').matches)status.textContent='Você já está usando o aplicativo instalado.';
  scheduleWarm();
 }
 function notice(host,message,error=false){
  let output=host.querySelector(':scope > .request-message');
  if(!output){output=document.createElement('p');output.className='request-message';output.setAttribute('role','status');output.setAttribute('aria-live','polite');host.append(output);}
  output.textContent=message;output.classList.toggle('request-error',error);
 }
 function clearLoading(){
  document.body.classList.remove('navigating');
  document.querySelectorAll('.nav-pending').forEach(link=>{link.classList.remove('nav-pending');link.removeAttribute('aria-busy');});
 }
 async function readPage(url,options={}){
  const response=await fetch(url,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'},...options});
  if(!response.headers.get('Content-Type')?.includes('text/html'))throw Error('Não foi possível abrir esta tela.');
  const html=await response.text(),doc=new DOMParser().parseFromString(html,'text/html');
  const main=doc.querySelector('main.container');
  if(!main)throw Error('Resposta incompleta. Tente novamente.');
  if(!response.ok){const message=main.querySelector('.error-text, .alert.error, .panel p')?.textContent;throw Error(message||'Não foi possível concluir a ação.');}
  return {html,url:response.url};
 }
 function render(page,{scroll=0,preserve=[]}={}){
  const doc=new DOMParser().parseFromString(page.html,'text/html');
  const main=doc.querySelector('main.container');
  for(const original of preserve){
   const replacement=[...main.querySelectorAll('form')].find(form=>formKey(form)===formKey(original));
   if(!replacement||replacement.querySelector('fieldset[disabled]'))continue;
   // Mantém outros formulários não enviados, inclusive arquivos selecionados.
   for(const name of ['version','csrf_token']){
    const fresh=replacement.elements.namedItem(name),old=original.elements.namedItem(name);
    if(fresh&&old)old.value=fresh.value;
   }
   replacement.replaceWith(original);
  }
  document.querySelector('main.container').replaceWith(main);
  for(const selector of ['.top','.nav','.mobile-nav','#app-menu','footer']){
   const old=document.querySelector(selector),fresh=doc.querySelector(selector);
   if(old&&fresh&&(selector==='.nav'||selector==='.mobile-nav')){
    const links=node=>[...node.querySelectorAll('a')].map(link=>link.getAttribute('href')).join('|');
    if(links(old)!==links(fresh)){old.replaceWith(fresh);continue;}
    // Mantém os nós do menu montados; muda apenas a seleção ativa.
    for(const control of old.querySelectorAll('a,button')){
     const candidate=[...fresh.querySelectorAll('a,button')].find(item=>item.tagName===control.tagName&&(control.tagName==='A'?item.getAttribute('href')===control.getAttribute('href'):item.hasAttribute('data-open-menu')));
     if(candidate){control.className=candidate.className;const current=candidate.getAttribute('aria-current');if(current)control.setAttribute('aria-current',current);else control.removeAttribute('aria-current');control.removeAttribute('aria-busy');}
    }
   }else if(old&&fresh&&selector==='.top'&&old.textContent===fresh.textContent){
    const token=fresh.querySelector('[name=csrf_token]'),previous=old.querySelector('[name=csrf_token]');if(token&&previous)previous.value=token.value;
   }else if(old&&fresh)old.replaceWith(fresh);else if(old)old.remove();else if(fresh)document.body.insertBefore(fresh,main);
  }
  document.body.className=doc.body.className;
  document.title=doc.title;visibleURL=page.url;
  initialize();
  requestAnimationFrame(()=>window.scrollTo({top:scroll,behavior:'instant'}));
 }
 function scheduleWarm(){
  if(!authenticated()||navigator.onLine===false||saving)return;
  const epoch=generation;
  setTimeout(async()=>{
   if(epoch!==generation||saving)return;
   const links=[...document.querySelectorAll('.mobile-nav a')];
   for(const link of links){
    const target=key(link.href);
    if(target===key(location.href)||warming.has(target)||(pages.get(target)?.time>Date.now()-TTL))continue;
    warming.add(target);
    try{
     const page=await readPage(link.href);
     if(epoch===generation&&key(page.url)===target&&new DOMParser().parseFromString(page.html,'text/html').body.classList.contains('authenticated'))pages.set(target,{...page,time:Date.now()});
    }catch{}finally{warming.delete(target);}
    if(epoch!==generation||saving)break;
   }
  },300);
 }
 async function navigate(url,{pop=false,link=null}={}){
  if(saving){if(pop)history.pushState({},'',visibleURL);notice(document.querySelector('main'),'Aguarde a confirmação do salvamento.');return;}
  const id=++sequence;
  navigation?.abort();navigation=new AbortController();
  document.getElementById('app-menu')?.close();
  clearLoading();
  if(link){link.classList.add('nav-pending');link.setAttribute('aria-busy','true');}
  document.body.classList.add('navigating');
  try{
   const target=key(url),cached=pages.get(target);
   // Pré-carregamento só em memória, por até 15s e consumido uma única vez.
   // Nunca salva telas privadas no service worker/localStorage.
   pages.delete(target);
   const page=cached&&cached.time>Date.now()-TTL?cached:await readPage(url,{signal:navigation.signal});
   if(id!==sequence)return;
   if(!pop)history.pushState({},'',page.url);else history.replaceState({},'',page.url);
   render(page);
  }catch(error){
   if(error.name==='AbortError'||id!==sequence)return;
   if(pop)history.replaceState({},'',visibleURL);
   notice(document.querySelector('main'),navigator.onLine===false?'Sem conexão. Conecte-se para abrir esta tela.':error.message,true);
  }finally{if(id===sequence)clearLoading();}
 }
 async function submit(form,button){
  if(saving)return;
  if(navigator.onLine===false){notice(form,'Sem conexão. Seu preenchimento permanece aqui; conecte-se para salvar.',true);return;}
  const photoFiles=form.matches('[data-photo-batch]')?[...(form.elements.namedItem('file')?.files||[])]:[];
  if(photoFiles.some(file=>file.size>8*1024*1024)){notice(form,'Cada foto deve ter até 8 MB. Remova os arquivos maiores e tente novamente.',true);return;}
  let batch=photoFiles.length?photoBatches.get(form):null;
  if(photoFiles.length&&(!batch||batch.files.length!==photoFiles.length||batch.files.some((file,i)=>file!==photoFiles[i]))){batch={files:photoFiles,index:0};photoBatches.set(form,batch);}
  saving=true;generation++;pages.clear();navigation?.abort();sequence++;clearLoading();
  const data=new FormData(form);
  // FormData(form) não inclui o botão: preserva toggle/remove e outras ações.
  if(button?.name)data.append(button.name,button.value);
  const savedScroll=window.scrollY, originalLabel=button?.innerHTML;
  const opened=[...document.querySelectorAll('details[open]')].map(row=>row.className+'|'+row.querySelector('summary')?.textContent);
  const others=[...document.querySelectorAll('form[data-dirty]')].filter(other=>other!==form);
  form.setAttribute('aria-busy','true');form.dataset.sending='true';
  if(button){button.disabled=true;button.setAttribute('aria-busy','true');if(button.classList.contains('icon-button'))button.innerHTML='<span class="button-spinner" aria-hidden="true"></span>';else button.textContent='Salvando…';}
  notice(form,'Salvando…');
  try{
   let page;
   do {
    const body=batch?new FormData(form):data;
    if(batch){
     body.set('file',batch.files[batch.index]);
     const progress='Enviando foto '+(batch.index+1)+' de '+batch.files.length+'…';
     notice(form,progress);if(button)button.textContent=progress;
    }
    page=await readPage(formURL(form),{method:'POST',body});
    const doc=new DOMParser().parseFromString(page.html,'text/html');
    const error=doc.querySelector('main .alert.error, main .error-text');
    if(error)throw Error(error.textContent.trim());
    if(authenticated()&&!doc.body.classList.contains('authenticated')&&key(formURL(form))!=='/logout'){
     notice(form,'Sua sessão expirou. Entre novamente para salvar.',true);
     const login=document.createElement('a');login.href='/login';login.textContent='Entrar novamente';form.querySelector('.request-message').append(' ',login);return;
    }
    if(batch){
     const fresh=[...doc.querySelectorAll('form')].find(candidate=>formKey(candidate)===formKey(form));
     const version=fresh?.elements.namedItem('version')?.value;
     if(version)document.querySelectorAll('main.container input[name="version"]').forEach(input=>input.value=version);
     batch.index++;
    }
   } while(batch&&batch.index<batch.files.length);
   if(batch)photoBatches.delete(form);
   pages.clear();
   const same=key(page.url)===key(location.href);
   if(!same)history.pushState({},'',page.url);
   render(page,{scroll:same?savedScroll:0,preserve:same?others:[]});
   if(same){
    document.querySelectorAll('details').forEach(row=>{if(opened.includes(row.className+'|'+row.querySelector('summary')?.textContent))row.open=true;});
    const fresh=[...document.querySelectorAll('form')].find(candidate=>formKey(candidate)===formKey(form));
    if(fresh)notice(fresh,batch?batch.files.length+' foto(s) anexada(s).':'Salvo.');
   }
  }catch(error){
   const batchProgress=batch?batch.index+' de '+batch.files.length+' foto(s) enviada(s). Clique novamente para enviar as restantes. ':'';
   notice(form,batchProgress+(navigator.onLine===false?'A conexão caiu. Não foi possível confirmar o salvamento. Confira a OS antes de repetir.':error.message+' Seu preenchimento foi mantido.'),true);
  }finally{
   saving=false;form.removeAttribute('aria-busy');delete form.dataset.sending;
   if(button){button.disabled=false;button.removeAttribute('aria-busy');button.innerHTML=originalLabel;}
   scheduleWarm();
  }
 }
 let photoGallery=[],photoIndex=0;
 function showOrderPhoto(dialog,link){
  const image=dialog.querySelector('img');image.src=link.href;image.alt=link.dataset.caption||'Foto do atendimento';
  const count=dialog.querySelector('[data-photo-count]');if(count)count.textContent=(photoIndex+1)+' de '+photoGallery.length;
  dialog.querySelectorAll('[data-photo-prev],[data-photo-next]').forEach(button=>button.hidden=photoGallery.length<2);
  const form=dialog.querySelector('form');
  if(form&&link.dataset.editUrl){form.reset();delete form.dataset.dirty;form.querySelector('.request-message')?.remove();form.action=link.dataset.editUrl;form.elements.stage.value=link.dataset.stage;form.elements.caption.value=link.dataset.caption;}
 }
 function moveOrderPhoto(offset){
  const dialog=document.getElementById('photo-dialog');if(!dialog?.open||photoGallery.length<2)return;
  const form=dialog.querySelector('form');if(form?.dataset.dirty&&!confirm('Descartar as alterações não salvas desta foto?'))return;
  photoIndex=(photoIndex+offset+photoGallery.length)%photoGallery.length;showOrderPhoto(dialog,photoGallery[photoIndex]);
 }
 document.addEventListener('input',event=>{const form=event.target.closest('form');if(form)form.dataset.dirty='true';});
 document.addEventListener('change',event=>{
  const control=event.target;
  if(control.matches('[data-cover-upload]')){
   previewCover(control);

  }
  if(control.id==='flow-step-action'){
   const date=control.form.elements.date;
   date.disabled=control.value==='clear';date.required=!date.disabled;
   const time=control.form.elements.time;if(time)time.disabled=date.disabled;
  }
  if(control.matches('[data-show-password]')){const input=control.closest('form').querySelector('input[name=password]');if(input)input.type=control.checked?'text':'password';}
  const form=control.closest('form');if(form)form.dataset.dirty='true';
 });
 document.addEventListener('click',async event=>{
  const target=event.target.closest('button,a,dialog');if(!target)return;
  if(target.matches('[data-confirm]')&&!confirm(target.dataset.confirm)){event.preventDefault();return;}
  if(target.matches('[data-tab]')){event.preventDefault();activate(target);return;}
  if(target.matches('[data-open-tab]')){const tab=document.querySelector('[data-tab="'+target.dataset.openTab+'"]');if(tab){activate(tab);tab.focus();}return;}
  if(target.matches('[data-photo-prev],[data-photo-next]')){moveOrderPhoto(target.matches('[data-photo-prev]')?-1:1);return;}
  const flowDialog=document.getElementById('flow-step-dialog');
  if(target.matches('[data-flow-step]')&&flowDialog){
   event.preventDefault();
   const form=flowDialog.querySelector('form');form.reset();delete form.dataset.dirty;
   form.querySelector('.request-message')?.remove();form.action=target.dataset.url;
   form.elements.version.value=target.dataset.version;
   const date=form.elements.date;date.disabled=false;date.required=true;
   date.value=target.dataset.date||date.dataset.today;
   const time=form.elements.time;if(time){time.disabled=false;time.value=target.dataset.time||'';}
   flowDialog.querySelector('h2').textContent=target.dataset.label;
   flowDialog.showModal();return;
  }
  if(target.matches('[data-close-flow]')){flowDialog?.close();return;}
  if(flowDialog&&target===flowDialog){
   const rect=flowDialog.getBoundingClientRect();
   if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)flowDialog.close();return;
  }
  const photoDialog=document.getElementById('photo-dialog');
  const photoLink=target.matches('[data-edit-photo]')?target.closest('figure').querySelector('[data-photo-dialog]'):target;
  if(photoDialog&&photoLink.matches('[data-photo-dialog]')&&event.button===0&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey){
   event.preventDefault();
   photoGallery=[...document.querySelectorAll('#photos-panel [data-photo-dialog]')];
   photoIndex=photoGallery.indexOf(photoLink);
   showOrderPhoto(photoDialog,photoLink);
   photoDialog.showModal();
   return;
  }
  if(photoDialog&&target===photoDialog){
   const rect=photoDialog.getBoundingClientRect();
   if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)photoDialog.close();
   return;
  }
  if(target.matches('[data-close-photo]')){photoDialog?.close();return;}
  const menu=document.getElementById('app-menu');
  if(target.matches('[data-open-menu]')){menu?.showModal();return;}
  if(target.matches('[data-close-menu]')){menu?.close();return;}
  if(target===menu){const rect=menu.getBoundingClientRect();if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)menu.close();return;}
  if(target.matches('[data-print]')){window.print();return;}
  if(target.id==='install-app'&&installation){await installation.prompt();installation=null;target.hidden=true;return;}
  if(!target.matches('a[href]')||event.defaultPrevented||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
  const url=new URL(target.href,location.href);
  if(url.origin!==location.origin||url.protocol!==location.protocol||target.hasAttribute('download')||(target.target&&target.target!=='_self')||url.hash||url.pathname==='/relatorios/exportar'||url.pathname.startsWith('/fotos/')||url.pathname.endsWith('/imprimir'))return;
  event.preventDefault();await navigate(url.href,{link:target});
 });
 document.addEventListener('submit',event=>{
  const form=event.target;
  if(event.defaultPrevented||!(form instanceof HTMLFormElement))return;
  if(form.getAttribute('target')&&form.getAttribute('target')!=='_self')return;
  const url=new URL(formURL(form));
  if(url.origin!==location.origin)return;
  event.preventDefault();
  if(formMethod(form)==='post')submit(form,event.submitter);
  else{url.search=new URLSearchParams(new FormData(form)).toString();navigate(url.href);}
 });
 document.addEventListener('keydown',event=>{
  if(document.getElementById('photo-dialog')?.open&&['ArrowLeft','ArrowRight'].includes(event.key)&&!event.target.matches?.('input,textarea,select')){event.preventDefault();moveOrderPhoto(event.key==='ArrowLeft'?-1:1);return;}
  if(!event.target.matches?.('[data-tab]')||!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
  event.preventDefault();const tabs=[...document.querySelectorAll('[data-tab]')],index=tabs.indexOf(event.target);
  const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
  activate(tabs[next]);tabs[next].focus();
 });
 window.addEventListener('popstate',()=>navigate(location.href,{pop:true}));
 window.addEventListener('beforeinstallprompt',event=>{event.preventDefault();installation=event;const button=document.getElementById('install-app');if(button)button.hidden=false;});
 window.addEventListener('appinstalled',()=>{installation=null;const button=document.getElementById('install-app');if(button)button.hidden=true;});
 media.addEventListener('change',()=>document.querySelectorAll('[data-flow-order]').forEach(row=>row.open=media.matches));
 window.addEventListener('pageshow',()=>{pages.clear();clearLoading();});
 if('serviceWorker' in navigator&&window.isSecureContext)navigator.serviceWorker.register('/sw.js',{scope:'/',updateViaCache:'none'}).catch(()=>{});
 initialize();
})();

