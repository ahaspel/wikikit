const test=require('node:test');
const assert=require('node:assert/strict');
const {service,Problem}=require('./service.cjs');
const {client,corrected}=require('./github.cjs');
const {createHash,generateKeyPairSync}=require('node:crypto');
const user={uid:'123',login:'first'}, next={uid:'456',login:'second'};
function fixture(n=2) {
  const records=new Map();
  let i=0;
  const db={
    async read(k){return structuredClone(records.get(k));},
    async write(k,v,version){
      if((version??null)!==(records.get(k)?.version??null))throw new Problem('retry');
      records.set(k,structuredClone({...v,version:++i}));
      return i;
    }
  };
  const pages=Object.fromEntries(Array.from({length:n},(_,i)=>['page'+i,{}]));
  const book={open:true,pages,batch:1};
  const github={async propose(){return 17;},async review(){return 'merged';}};
  const now={value:0};
  const {run,catalog}=service({books:{one:book,two:{...book}},db,github,clock:()=>now.value});
  return {go:(action,fields={},who=user)=>run(who,{action,slug:'one',...fields}),catalog,github,now,book,
    reconcile:service({books:{one:book},db,github,clock:()=>now.value}).reconcile};
}
function input(job) {
  return {revision:job.revision,id:job.id,page:job.pages[0],head:'h',text:'revised',checked:true};
}
test('a verified merge stays visible only to the volunteer, including after their next claim',async()=>{
  const {go,book,github,catalog,reconcile}=fixture();
  book.repo='example/book';
  book.pages.page0.label='Vol. 1, p. 871';
  const data=input(await go('claim'));
  await go('save',data);
  await go('submit',{...data,revision:1});
  github.review=async()=> 'open';
  await assert.rejects(reconcile('one',18),/No such/);
  assert.equal((await reconcile('one',17)).phase,'submitted');
  assert.equal((await catalog(user))[0].accepted,undefined);
  github.review=async()=> 'merged';
  assert.equal((await reconcile('one',17)).phase,'accepted');
  const receipt={pr:17,pages:['Vol. 1, p. 871']};
  assert.deepEqual((await catalog(user))[0].accepted,receipt);
  for(const who of [null,next]) assert.equal((await catalog(who))[0].accepted,undefined);
  assert.deepEqual((await go('claim')).pages,['page1']);
  assert.equal((await reconcile('one',17)).phase,'accepted');
  assert.deepEqual((await catalog(user))[0].accepted,receipt);
});
test('add only after saving, skip claimed pages, preserve edits and submit together',async()=>{
  const {go,github}=fixture(7);
  const job=await go('claim');
  const data=input(job);
  await go('claim',{},next);
  await assert.rejects(go('extend',data),/Save the current/);
  await assert.rejects(go('returnLast',data),/unused/);
  for(const page of ['page0','page2','page3','page4','page5']) {
    const saved=await go('save',{...data,page});
    data.revision=saved.revision;
    await assert.rejects(go('returnLast',data),/unused/);
    if(page==='page5') break;
    const more=await go('extend',data);
    await assert.rejects(go('extend',data),/changed/);
    data.revision=more.revision;
  }
  await assert.rejects(go('extend',data),/No more/);
  const restored=await go('load');
  assert.deepEqual(restored.pages,['page0','page2','page3','page4','page5']);
  assert.equal(restored.rows.page0.text,'revised');
  assert.equal(restored.canExtend,false);
  github.propose=async(book,job,rows)=>{
    assert.deepEqual(rows,restored.rows);
    return 18;
  };
  assert.deepEqual(await go('submit',data),{pr:18,canClaim:true});
  await assert.rejects(go('extend',data),/under review/);
});
test('account and book isolation, one assignment per account per book',async()=>{
  const {go}=fixture();
  await assert.rejects(go('claim',{},null),/Sign in/);
  await assert.rejects(go('claim',{slug:'constructor'}),/Unknown book/);
  const a=await go('claim');
  assert.deepEqual(a,await go('claim'));
  assert.notEqual((await go('claim',{slug:'two'})).id,a.id);
  const b=await go('claim',{},next);
  assert.notEqual(a.pages[0],b.pages[0]);
  await assert.rejects(go('save',{...input(a),page:b.pages[0]}),/not assigned/);
  await assert.rejects(go('save',input(a),next),/changed/);
});
test('simultaneous claims cannot assign one page twice',async()=>{
  const {go}=fixture(1);
  const both=await Promise.allSettled([go('claim'),go('claim',{},next)]);
  assert.equal(both.filter(r=>r.status==='fulfilled').length,1);
  await assert.rejects(go('claim',{},both[0].status==='fulfilled'?next:user),/no pages/);
});
test('closed title, release, expiry and private draft isolation',async()=>{
  const {go,now,book}=fixture(1);
  book.open=false;
  await assert.rejects(go('claim'),/no pages/);
  book.open=true;
  const job=await go('claim');
  await go('save',input(job));
  assert.equal((await go('load')).rows.page0.text,'revised');
  now.value=8*86400;
  await assert.rejects(go('load'),/expired/);
  const fresh=await go('claim',{},next);
  assert.deepEqual(fresh.rows,{});
  await go('release',input(fresh),next);
  assert.deepEqual((await go('claim')).rows,{});
});
test('stale tabs, invalid edits, partial batches and retries',async()=>{
  const {go,book,github}=fixture();
  book.batch=2;
  const data=input(await go('claim'));
  await assert.rejects(go('save',{...data,text:'</noinclude>'}),/Check/);
  await assert.rejects(go('submit',data),/Save at least/);
  await go('save',data);
  await assert.rejects(go('save',data),/changed/);
  data.revision++;
  await go('save',{...data,page:'page1'});
  data.revision++;
  github.propose=async()=>{throw new Error('temporary');};
  await assert.rejects(go('submit',data),/temporary/);
  assert.equal((await go('load')).phase,'sending');
  github.propose=async()=>42;
  assert.deepEqual(await go('submit',data),{pr:42,canClaim:false});
  assert.deepEqual(await go('submit',data),{pr:42,canClaim:false});
  await assert.rejects(go('release',data),/under review/);
  assert.equal((await go('review')).phase,'accepted');
  await assert.rejects(go('claim'),/no pages/);
});
test('partial submission retries send every saved page once and reserve the untouched page',async()=>{
  const {go,github,catalog}=fixture(3);
  const data=input(await go('claim'));
  for(const page of ['page0','page1']) {
    data.revision=(await go('save',{...data,page,checked:page==='page1'})).revision;
    data.revision=(await go('extend',data)).revision;
  }
  data.revision=(await go('save',{...data,checked:false,text:'last edit'})).revision;
  github.propose=async()=>{throw new Error('offline');};
  await assert.rejects(go('submit',data),/offline/);
  assert.equal((await catalog(next))[0].remaining,0);
  assert.equal((await go('load')).pages.length,3);
  github.propose=async(book,job,rows)=>{
    assert.deepEqual(job.pages,['page0','page1']);
    assert.deepEqual(Object.keys(rows),job.pages);
    assert.equal(rows.page0.text,'last edit');
    return 99;
  };
  const result=await go('submit',data);
  assert.deepEqual(await go('submit',data),result);
  assert.deepEqual(result.continuation.pages,['page2']);
  const draft=await go('load');
  assert.equal(draft.id,result.continuation.id);
  assert.deepEqual(draft.rows,{});
  await go('save',input(draft));
  assert.equal((await go('review')).phase,'accepted');
  assert.equal((await go('load')).rows.page2.text,'revised');
});
test('independent reviews can finish out of order during a new draft',async()=>{
  const {go,github,catalog,reconcile}=fixture(3);
  let pr=20;
  github.propose=async()=>++pr;
  for(const page of ['page0','page1']) {
    const data=input(await go('claim'));
    assert.equal(data.page,page);
    await go('save',data);
    await go('submit',{...data,revision:1});
  }
  const draft=input(await go('claim'));
  assert.equal(draft.page,'page2');
  await go('save',draft);
  const [a,b]=(await catalog(user))[0].pending;
  assert.deepEqual((await catalog(next))[0].pending,[]);
  await assert.rejects(go('review',{reviewId:b.id},next),/Review changed/);
  assert.equal((await reconcile('one',22)).phase,'accepted');
  github.review=async()=> 'closed';
  assert.equal((await go('review',{reviewId:a.id})).phase,'closed');
  assert.equal((await go('load')).rows.page2.text,'revised');
  assert.deepEqual((await go('claim',{},next)).pages,['page0']);
});
test('closed PR releases the page, merged PR retires it',async()=>{
  const {go,github,catalog}=fixture();
  const job=await go('claim');
  const draft=input(job);
  await go('save',draft);
  await go('submit',{...draft,revision:1});
  assert.equal((await catalog(next))[0].pr,undefined);
  github.review=async()=> 'closed';
  await go('review');
  assert.equal((await catalog())[0].remaining,2);
});
test('GitHub adapter writes only the assigned file and proposes a PR once',async()=>{
  const raw=Buffer.from(JSON.stringify({raw_text:'<noinclude>header</noinclude>old<noinclude>footer</noinclude>',provenance:{}}));
  const page={path:'data/supplied/vol_01/vol01-page0897.json',digest:createHash('sha256').update(raw).digest('hex'),label:'Page 871'};
  const app={client_id:'app',pem:generateKeyPairSync('rsa',{modulusLength:2048}).privateKey};
  const book={repo:'example/book',base:'master',pages:{page},slug:'example'};
  const job={id:'abc',login:'reader',uid:'42',pages:['page']};
  let opened=false;
  const writes=[];
  const git=client(app,async (path,token,body)=>{
    if(path.endsWith('/installation'))return {id:1};
    if(path.endsWith('/access_tokens'))return {token:'installation'};
    assert.equal(token,'installation');
    if(path.includes('pulls?'))return opened?[{number:42}]:[];
    if(path.includes('matching-refs'))return [];
    if(path.endsWith('/commits/master'))return {sha:'base',commit:{tree:{sha:'tree'}}};
    if(path.includes('/contents/'))return {content:raw.toString('base64')};
    writes.push(body);
    if(path.endsWith('/pulls')) {opened=true;return {number:42};}
    return {sha:'test'};
  });
  const rows={page:{head:'A',text:'new',updated_by:'reader',updated_at:'today'}};
  for(let i=0;i<2;i++) assert.equal(await git.propose(book,job,rows),42);
  assert.equal(writes.length,4);
  assert.equal(writes[0].tree[0].path,page.path);
  assert.match(writes[0].tree[0].content,/new<noinclude>footer/);
  assert.equal(writes[2].ref,'refs/heads/contrib/reader-abc');
  assert.equal(writes[3].base,'master');
  opened=false;
  page.digest='changed';
  await assert.rejects(git.propose(book,job,rows),/source has changed/);
  assert.equal(writes.length,4);
});
