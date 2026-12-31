const {randomUUID}=require("node:crypto");

class Problem extends Error {
  constructor(message, status=409) { super(message); this.status = status; }
}
function requireThat(ok, message, code) {
  if (!ok) throw new Problem(message, code);
}
const week = 7 * 86400;
const pageLimit = 5;
const available = (book, jobs) => {
  const taken = new Set(jobs.flatMap(j => j.pages));
  return Object.keys(book.pages).filter(id => !taken.has(id));
};
const active = (job, now) => job.phase !== 'draft' || job.expires > now;

function service({books, db, github, clock=()=>Math.floor(Date.now()/1000)}) {
  async function jobs(slug) {
    const old = await db.read('queue/'+slug);
    return {version:old?.version, list:(old?.list || []).filter(job => active(job,clock()))};
  }
  async function catalog(user) {
    return Promise.all(Object.entries(books).map(async ([slug,book]) => {
      const {list} = await jobs(slug);
      const mine = list.find(j => user && j.uid===user.uid && ['draft','sending'].includes(j.phase));
      const pending = list.filter(j=>user && j.uid===user.uid && j.phase==='submitted')
        .map(({id,pr})=>({id,pr}));
      const last = user && list.findLast(j => j.uid===user.uid && j.phase==='accepted');
      const accepted = last ? {pr:last.pr, pages:last.pages.map(id=>book.pages[id]?.label || id)} : undefined;
      const {title,description,batch} = book;
      return {slug,title,description,batch,open:book.open,repo:book.repo,accepted,
        remaining:available(book,list).length, phase:mine?.phase,pending};
    }));
  }
  async function run(user, {action,slug,id,revision,page,head,text,checked,reviewId}) {
    requireThat(user,'Sign in with GitHub to continue.',401);
    requireThat(Object.hasOwn(books,slug),'Unknown book.',404);
    const book = books[slug];
    const queue = await jobs(slug);
    const persist = async () => {
      queue.version=await db.write('queue/'+slug,{list:queue.list},queue.version);
    };
    const mine=queue.list.filter(j=>j.uid===user.uid && j.phase!=='accepted');
    let job;
    if(action==='review') {
      job=mine.find(j=>j.phase==='submitted' && (!reviewId || j.id===reviewId));
      if(reviewId) requireThat(job,'Review changed.');
    } else if(action==='claim' || action==='load') {
      job=mine.find(j=>j.phase==='draft' || j.phase==='sending');
    } else {
      job=mine.find(j=>j.id===id);
      requireThat(job,'This desk has changed. Reload before continuing.');
    }
    if (action==='claim' && !job) {
      const pages=available(book,queue.list).slice(0,book.batch);
      requireThat(book.open && pages.length,'There are no pages available at present.');
      job={id:randomUUID(),uid:user.uid,login:user.login,pages,phase:'draft',revision:0,
        expires:clock()+week,rows:{}};
      queue.list.push(job);
      await persist();
    }
    requireThat(job,'Your assignment has expired. Please choose another page.');
    const roomForMore=()=>book.open && job.pages.length<pageLimit && available(book,queue.list).length>0;
    if (action==='review' && job.phase==='submitted') {
      const status=await github.review(book,job);
      if (status==='merged') {
        job.phase='accepted';
        job.rows={};
        await persist();
      } else if (status==='closed') {
        queue.list=queue.list.filter(j=>j!==job);
        await persist();
        return {phase:'closed'};
      }
    }
    if (action==='load' || action==='claim' || action==='review') {
      const rows={};
      if (job.phase==='draft' || job.phase==='sending') {
        for(const [pid,ref] of Object.entries(job.rows)) {
          const saved=await db.read(ref.key);
          requireThat(saved,'Draft unavailable. Contact the editor.');
          rows[pid]=saved.row;
        }
      }
      return {...job,rows,canExtend:job.phase==='draft' && roomForMore()};
    }
    requireThat(job.id===id && revision===job.revision,'This desk has changed. Reload before continuing.');
    if (action==='extend' || action==='returnLast') {
      requireThat(job.phase==='draft','Submitted pages are already under review.');
      if (action==='extend') {
        requireThat(job.pages.every(p=>job.rows[p]),'Save the current pages first.');
        requireThat(roomForMore(),'No more pages can be added. Submit your saved pages for review.');
        job.pages.push(available(book,queue.list)[0]);
      } else {
        requireThat(job.pages.length>book.batch && !job.rows[job.pages.at(-1)],
          'Only an unused extra page can be returned.');
        job.pages.pop();
      }
      job.revision++;
      await persist();
      return {pages:job.pages,revision:job.revision,canExtend:roomForMore()};
    }
    if (action==='release') {
      requireThat(job.phase==='draft','Submitted pages are already under review.');
      queue.list=queue.list.filter(j=>j!==job);
      await persist();
      return {released:true};
    }
    if (action==='save') {
      requireThat(job.phase==='draft' && job.pages.includes(page),'This page is not assigned to you.',403);
      requireThat(typeof text==='string' && typeof head==='string' && typeof checked==='boolean'
        && text.trim() && Buffer.byteLength(text)<=90000 && Buffer.byteLength(head)<=3000
        && !/<\s*\/?\s*(noinclude|pagequality)\b|\x00/i.test(head+text),'Check the text and running head.',400);
      const key='draft/'+job.id+'/'+randomUUID();
      // A save renews the entire batch, including pages saved earlier.
      for (const [pid,ref] of Object.entries(job.rows)) {
        if (pid===page) continue;
        const saved=await db.read(ref.key);
        requireThat(saved,'Draft unavailable. Contact the editor.');
        await db.write(ref.key,{row:saved.row},saved.version,clock()+2*week);
      }
      const row={head,text,status:checked?'checked':'unchecked',updated_by:job.login,updated_at:new Date(clock()*1000).toISOString()};
      await db.write(key,{row},null,clock()+2*week);
      job.rows[page]={key,checked};
      job.expires=clock()+week;
      job.revision++;
      await persist();
      return {revision:job.revision};
    }
    requireThat(action==='submit','Unknown command.',400);
    const receipt=()=>{
      const result={pr:job.pr,canClaim:book.open && available(book,queue.list).length>0};
      if(job.continuation) result.continuation=job.continuation;
      return result;
    };
    if(job.phase==='submitted') return receipt();
    const savedPages=job.pages.filter(p=>job.rows[p]);
    const remaining=job.pages.filter(p=>!job.rows[p]);
    requireThat(savedPages.length,'Save at least one page before submitting.');
    if(job.phase!=='sending') {
      job.phase='sending';
      await persist();
    }
    const rows={};
    for(const p of savedPages) {
      const saved=await db.read(job.rows[p].key);
      requireThat(saved,'Draft unavailable. Contact the editor.');
      rows[p]=saved.row;
    }
    // Reserve the entire desk through retries. Split it in one conditional
    // queue write only after GitHub has created the saved pages' PR.
    const pr=await github.propose(book,{...job,pages:savedPages},rows);
    if(remaining.length) {
      const next={id:randomUUID(),pages:remaining,revision:0};
      queue.list.push({...next,uid:job.uid,login:job.login,phase:'draft',expires:clock()+week,rows:{}});
      job.continuation={...next,canExtend:book.open && remaining.length<pageLimit && available(book,queue.list).length>0};
      job.pages=savedPages;
    }
    job.pr=pr;
    job.phase='submitted';
    await persist();
    return receipt();
  }
  // Recheck a specific pending PR from a trusted maintenance invocation.
  // The volunteer identity and repository always come from the stored queue.
  async function reconcile(slug,pr) {
    requireThat(Object.hasOwn(books,slug) && Number.isSafeInteger(pr),'Invalid review.',400);
    const job=(await jobs(slug)).list.find(j=>j.pr===pr);
    requireThat(job,'No such submission.',404);
    if(job.phase==='accepted') return {phase:job.phase};
    requireThat(job.phase==='submitted','No pending review.');
    const result=await run({uid:job.uid},{action:'review',slug,reviewId:job.id});
    return {phase:result.phase};
  }
  return {catalog,run,reconcile};
}

module.exports={Problem,requireThat,service};
