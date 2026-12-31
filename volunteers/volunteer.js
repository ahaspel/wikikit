'use strict';
const picker = '/volunteer.html';
const sessionKey = 'rr-desk-session';
const config = fetch('/volunteer-api.json',{cache:'no-store'}).then(r=>r.json());
async function api(action,fields={}) {
  const {endpoint}=await config;
  const token=sessionStorage.getItem(sessionKey);
  const response=await fetch(endpoint,{method:'POST',credentials:'omit',headers:{
    'Content-Type':'application/json',...(token?{Authorization:'Bearer '+token}:{})},
    body:JSON.stringify({...fields,action})});
  const result=await response.json();
  if(!response.ok) throw new Error(result.error || 'Please retry in a moment.');
  return result;
}
async function leave() {
  try { await api('logout'); }
  finally {sessionStorage.removeItem(sessionKey); location.replace(picker);}
}

function receipt(book) {
  const p=document.createElement('p');
  const link=document.createElement('a');
  link.href='https://github.com/'+book.repo+'/pull/'+book.accepted.pr;
  link.textContent='View accepted submission #'+book.accepted.pr;
  p.append('Thank you! Your proofreading was accepted for '+book.title+' — '+book.accepted.pages.join(', ')+'. ',link);
  return p;
}

function nextLabel(book) {
  const unit=book.batch===1?'page':'batch';
  return book.accepted || book.pending?.length?'Get the next '+unit:'Start proofreading';
}

async function claim(book) {
  const job=await api('claim',{slug:book.slug});
  if(job.phase==='submitted') {
    location.assign(picker);
    return;
  }
  location.assign('/volunteer/'+book.slug+'/desk.html');
}

const volunteerDesk = {
  async load(state) {
    this.slug=state.site.volunteer;
    const preview=location.search==='?preview';
    let signedInBook;
    if (sessionStorage.getItem(sessionKey)) {
      const {books,login}=await api('catalog');
      const book=books.find(b=>b.slug===this.slug);
      if (login) signedInBook=book;
      if (login && book?.accepted) {
        const thanks=receipt(book);
        thanks.className='notice';
        document.querySelector('#status').before(thanks);
      }
      if (!preview && (!login || !book?.phase || book.phase==='submitted')) {
        location.replace(picker);
        throw new Error('Returning to the library…');
      }
    } else if (!preview) {
      location.replace(picker);
      throw new Error('Sign in to see your assignments.');
    }
    if (preview) {
      state.site.person='Sample page';
      state.desk.pages=state.desk.pages.slice(0,1);
      document.querySelector('#help').open=false;
      const status=document.querySelector('#status');
      status.hidden=false;
      status.textContent='This is a fixed, read-only sample. ';
      const book=signedInBook;
      if (book && !book.phase && book.ready && book.open && book.remaining) {
        const start=document.createElement('button');
        start.type='button';
        start.className='btn primary';
        start.textContent=nextLabel(book);
        start.onclick=async()=>{
          start.disabled=true;
          try { await claim(book); }
          catch(e){ status.textContent=e.message+' Choose All books to try again.'; }
        };
        status.append(start);
      } else {
        const link=document.createElement('a');
        const assigned=book && ['draft','sending'].includes(book.phase);
        link.href=assigned?'/volunteer/'+this.slug+'/desk.html':picker;
        link.textContent=assigned?'Open your assigned pages':book?'View assignments':'Sign in to request a page';
        status.append(link);
      }
      return;
    }
    this.job=await api('load',{slug:this.slug});
    this.state=state;
    const job=this.job;
    if (!['draft','sending'].includes(job.phase)) {location.replace(picker);throw new Error('Returning to the library…');}
    this.pool=new Map(state.desk.pages.map(p=>[p.id,p]));
    state.desk.pages=this.assigned(job.pages);
    this.initialSize=signedInBook.batch;
    state.site.person=state.login=job.login;
    state.site.waiting=job.pages.length;
    for(const [id,row] of Object.entries(job.rows)) state.inbox[id]={row};
    state.canPush=true;
    document.querySelector('#whoName').textContent=job.login;
    document.querySelector('#who').hidden=false;
    document.querySelector('#help').open=false;
    this.more=document.createElement('button');
    this.more.type='button';
    this.more.className='btn';
    this.more.hidden=true;
    this.more.onclick=()=>this.changePages(state);
    document.querySelector('#sendBtn').before(this.more);
    this.savedNav=document.createElement('div');
    this.savedNav.className='bar';
    document.querySelector('#status').before(this.savedNav);
    if(job.phase==='sending') {
      document.querySelector('#sendBtn').textContent='Retry submission';
      document.querySelector('#status').textContent='Your submission is saved. Retry to finish sending it.';
      document.querySelector('#status').hidden=false;
    }
  },
  assigned(ids) {
    const pages=ids.map(id=>this.pool.get(id));
    if (pages.some(p=>!p)) throw new Error('New pages are available. Reload the desk to continue.');
    return pages;
  },
  refresh(state) {
    const saved=state.desk.pages.filter(p=>state.inbox[p.id]);
    const pick=document.querySelector('#pagePick');
    const send=document.querySelector('#sendBtn');
    this.savedNav.hidden=this.job.phase==='submitted' || !saved.length || state.desk.pages.length===1;
    if(!this.savedNav.hidden) {
      this.savedNav.replaceChildren('Saved pages ');
      for(const p of saved) {
        const link=document.createElement('button');
        link.type='button';
        link.className='linkish';
        link.textContent=p.label+(isDirty(p)?' (unsaved changes)':'');
        link.disabled=state.busy || p.id===pick.value;
        link.onclick=()=>{pick.value=p.id;showPage();};
        this.savedNav.append(link);
      }
    }
    if(this.job.phase==='submitted') {
      this.more.hidden=!this.job.canClaim;
      this.more.disabled=state.busy;
      this.more.textContent='Get another page';
      document.querySelector('#sendBtn').hidden=true;
      return;
    }
    const pages=state.desk.pages;
    const clean=!pages.some(isDirty);
    const complete=pages.length===saved.length;
    const unused=pages.length>this.initialSize && !state.inbox[pages.at(-1).id];
    this.more.hidden=this.job.phase!=='draft' || !(complete?this.job.canExtend:unused);
    this.more.textContent=complete?'Get another page':'Return unused page';
    this.more.disabled=state.busy || !clean;
    send.hidden=false;
    send.textContent=this.job.phase==='sending'?'Retry submission':
      'Submit for review'+(saved.length?' ('+saved.length+')':'');
    send.disabled=state.busy || !saved.length;
  },
  displayPages(state,pages,selected) {
    state.desk.pages=pages;
    state.site.waiting=pages.length;
    const pick=document.querySelector('#pagePick');
    const alreadyOpen=pick.value===selected;
    pick.replaceChildren();
    for(const page of pages) pick.append(new Option(page.label,page.id));
    pick.value=selected;
    // Preserve the cursor and scroll position when submitting other pages.
    if(!alreadyOpen) showPage();
  },
  async changePages(state) {
    if(state.busy || state.desk.pages.some(isDirty)) return;
    const extending=state.desk.pages.every(p=>state.inbox[p.id]);
    state.busy=true;
    refreshState();
    try {
      const fresh=this.job.phase==='submitted';
      const update=fresh?await api('claim',{slug:this.slug}):await this.request(extending?'extend':'returnLast');
      const pages=this.assigned(update.pages);
      if(fresh) {
        this.job=update;
        state.inbox={};
        state.drafts={};
        for(const [id,row] of Object.entries(update.rows)) state.inbox[id]={row};
        document.querySelector('#sendBtn').textContent=update.phase==='sending'?'Retry submission':'Submit for review';
      } else Object.assign(this.job,update);
      this.displayPages(state,pages,pages.at(-1).id);
      setStatus(extending?'Now proofreading '+pages.at(-1).label+'.':'Unused page returned. Your work is saved.','');
    } catch(e) {
      setStatus(e.message,'warn');
    } finally {
      state.busy=false;
      refreshState();
    }
  },
  request(action,fields={}) {
    return api(action,{slug:this.slug,id:this.job.id,revision:this.job.revision,...fields});
  },
  async save(page,row) {
    const result=await this.request('save',{page,head:row.head,text:row.text,checked:row.status==='checked'});
    this.job.revision=result.revision;
    return {content:{sha:String(result.revision)}};
  },
  async submit() {
    const state=this.state;
    const result=await this.request('submit');
    if(result.continuation) {
      const next=result.continuation;
      const current=document.querySelector('#pagePick').value;
      this.job={...next,phase:'draft',login:this.job.login,rows:{}};
      state.inbox={};
      this.displayPages(state,this.assigned(next.pages),next.pages.includes(current)?current:next.pages[0]);
      setStatus('Saved pages submitted in pull request #'+result.pr+'. Your remaining work is still on the desk.','');
      return;
    }
    Object.assign(this.job,result,{phase:'submitted'});
    setStatus('Submitted for review in pull request #'+result.pr+'. '+
      (result.canClaim?'You can get another page now.':'No more pages are available right now.'),'');
  },
  logout:leave
};

async function authorize(client) {
  const bytes=crypto.getRandomValues(new Uint8Array(48));
  const encode=b=>btoa(String.fromCharCode(...b)).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
  const verifier=encode(bytes), state=crypto.randomUUID();
  const challenge=encode(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(verifier))));
  sessionStorage.setItem('rr-oauth',JSON.stringify({state,verifier}));
  const query=new URLSearchParams({state,client_id:client,redirect_uri:location.origin+picker,
    code_challenge_method:'S256',code_challenge:challenge});
  location.assign('https://github.com/login/oauth/authorize?'+query);
}

let checking=false;
let awaitingReview=false;
async function showBooks() {
  if(checking) return;
  checking=true;
  const notice=document.querySelector('#notice');
  const error=e=>{notice.textContent=e.message; notice.focus();};
  function button(parent,label,run) {
    const b=document.createElement('button');
    b.textContent=label;
    b.onclick=async()=>{
      b.disabled=true;
      try {await run();} catch(e){error(e);} finally {b.disabled=false;}
    };
    parent.append(b);
  }
  try {
    const q=new URLSearchParams(location.search);
    if(q.has('code') || q.has('error')) {
      history.replaceState(null,'',picker);
      const pending=JSON.parse(sessionStorage.getItem('rr-oauth'));
      sessionStorage.removeItem('rr-oauth');
      if(!pending || pending.state!==q.get('state') || !q.has('code')) throw new Error('Sign-in cancelled or expired. Reload to retry.');
      const {session}=await api('login',{code:q.get('code'),verifier:pending.verifier});
      sessionStorage.setItem(sessionKey,session);
    }
    let {clientId,books,login}=await api('catalog');
    awaitingReview=books.some(book=>book.pending?.length);
    let changed=false, closed=false;
    for(const book of books) for(const {id} of book.pending || []) {
      let review;
      try { review=await api('review',{slug:book.slug,reviewId:id}); }
      catch { continue; } // Review availability must not block new work.
      if(review.phase!=='submitted') changed=true;
      if(review.phase==='closed') closed=true;
    }
    if(changed) ({clientId,books,login}=await api('catalog'));
    awaitingReview=books.some(book=>book.pending?.length);
    const account=document.querySelector('#account');
    account.replaceChildren();
    if(login){
      account.append('Signed in as '+login+' · ');
      button(account,'Sign out',leave);
    }else if(clientId) button(account,'Sign in with GitHub',()=>authorize(clientId));
    else account.textContent='Volunteer registration is being set up.';
    const list=document.querySelector('#books');
    list.replaceChildren();
    let receipts=document.querySelector('#receipts');
    if(!receipts) {
      receipts=document.createElement('div');
      receipts.id='receipts';
      account.after(receipts);
    }
    receipts.replaceChildren(...books.filter(book=>login && book.accepted).map(receipt));
    notice.textContent=closed?'Review closed. You can choose a new assignment.':
      !login && clientId?'Returning volunteer? Sign in here to see your accepted pages. Each new tab needs its own sign-in.':'';
    for (const book of books) {
      const {slug}=book;
      const section=document.createElement('section');
      const title=document.createElement('h2');
      title.textContent=book.title;
      const info=document.createElement('p');
      info.textContent=book.description;
      const status=document.createElement('p');
      section.append(title,info);
      if(!login) {
        const preview=document.createElement('a');
        preview.href='/volunteer/'+slug+'/desk.html?preview';
        preview.textContent='View a sample page (read only) →';
        section.append(preview);
      }
      section.append(status);
      list.append(section);
      if(book.pending?.length) {
        const waiting=document.createElement('p');
        waiting.textContent='Awaiting editorial review. ';
        for(const {pr} of book.pending) {
          const link=document.createElement('a');
          link.href='https://github.com/'+book.repo+'/pull/'+pr;
          link.textContent='Submission #'+pr;
          waiting.append(link,' ');
        }
        section.append(waiting);
        button(section,'Check review status',showBooks);
      }
      if(book.phase) {
        status.textContent='You have an assignment in this book.';
        button(section,'Return to your desk',()=>location.assign('/volunteer/'+slug+'/desk.html'));
        if(book.phase==='draft') button(section,'Release pages',async()=>{
          if(!confirm('Release this assignment and discard your saved work?')) return;
          const {id,revision}=await api('load',{slug});
          await api('release',{slug,id,revision});
          await showBooks();
        });
      } else if(!book.ready) {
        status.textContent='Assignments are not open yet.';
      } else if(!book.open || !book.remaining) {
        status.textContent=book.open?'All available pages are currently assigned.':'Proofreading is closed for now.';
      } else {
        const n=Math.min(book.remaining,book.batch);
        status.textContent=book.remaining+' available · Start with '+n+' page'+(n===1?'':'s')+'.';
        if(login) button(section,nextLabel(book),()=>claim(book));
      }
    }
  } catch(e) {error(e);}
  finally {checking=false;}
}
if (document.querySelector('#books')) {
  showBooks();
  window.addEventListener('pageshow',event=>{if(event.persisted) showBooks();});
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden && awaitingReview) showBooks();
  });
  window.addEventListener('focus',()=>{if(awaitingReview) showBooks();});
}
