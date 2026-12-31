const {createHash,sign}=require('node:crypto');
const {Problem,requireThat}=require('./service.cjs');

const api = 'https://api.github.com';
const callback = 'https://referenceroom.org/volunteer.html';
const json64 = value=>Buffer.from(JSON.stringify(value)).toString('base64url');

async function request(path,token,body,method=body?'POST':'GET') {
  const response=await fetch(api+path,{method,headers:{
    'User-Agent':'Reference-Room-Proofreading','Accept':'application/vnd.github+json',
    'Authorization':'Bearer '+token,'Content-Type':'application/json'},
    body:body && JSON.stringify(body),signal:AbortSignal.timeout(7000)});
  if (!response.ok) {
    console.warn('GitHub',method,response.status,response.headers.get('x-github-request-id'));
    throw new Problem('GitHub could not complete this operation. Please retry or contact the editor.',502);
  }
  return response.json();
}

function corrected(raw,row) {
  const data=JSON.parse(raw);
  const end=data.raw_text.lastIndexOf('<noinclude>');
  requireThat(end>0 && !data.provenance.page_checked,'Page is no longer available.');
  const stamp={by:row.updated_by,at:row.updated_at};
  data.provenance.page_edited=stamp;
  data.provenance.page_checked=stamp;
  data.raw_text='<noinclude><pagequality level="3" user="proofreader" />'+row.head+'</noinclude>'+row.text+data.raw_text.slice(end);
  return JSON.stringify(data,null,1)+'\n';
}

function client(app, call=request) {
  async function login(code, verifier) {
    requireThat(typeof code==='string' && /^[\w-]{10,100}$/.test(code)
      && typeof verifier==='string' && /^[\w-]{43,128}$/.test(verifier),'Invalid authorization.',400);
    const response=await fetch('https://github.com/login/oauth/access_token',{
      method:'POST',headers:{Accept:'application/json','Content-Type':'application/json'},
      body:JSON.stringify({client_id:app.client_id,client_secret:app.client_secret,
        code,redirect_uri:callback,code_verifier:verifier}),signal:AbortSignal.timeout(8000)});
    const token=(await response.json()).access_token;
    requireThat(token,'Sign-in expired. Please try again.',401);
    const me=await call('/user',token);
    return {uid:String(me.id),login:me.login};
  }

  async function repo(book) {
    const now=Math.floor(Date.now()/1000);
    const content=json64({alg:'RS256',typ:'JWT'})+'.'+json64({iat:now-60,exp:now+480,iss:app.client_id});
    const jwt=content+'.'+sign('RSA-SHA256',Buffer.from(content),app.pem).toString('base64url');
    const root='/repos/'+book.repo;
    const install=await call(root+'/installation',jwt);
    const {token}=await call('/app/installations/'+install.id+'/access_tokens',jwt,{
      repositories:[book.repo.split('/')[1]],permissions:{contents:'write',pull_requests:'write'}});
    return (path,body)=>call(root+path,token,body);
  }
  async function review(book,job) {
    const git=await repo(book);
    const pr=await git('/pulls/'+job.pr);
    return pr.merged?'merged':pr.state;
  }
  async function propose(book,job,rows) {
    const git=await repo(book);
    // A unique branch per batch. Retries resume this branch, never force-push.
    const branch='contrib/'+job.login+'-'+job.id;
    const head=book.repo.split('/')[0]+':'+branch;
    const existing=await git('/pulls?state=all&head='+encodeURIComponent(head));
    if(existing.length) return existing[0].number;
    const refs=await git('/git/matching-refs/heads/'+branch);
    if (!refs.some(r=>r.ref==='refs/heads/'+branch)) {
      const base=await git('/commits/'+book.base);
      const tree=await Promise.all(job.pages.map(async pid=>{
        const {path,digest}=book.pages[pid];
        const file=await git('/contents/'+path+'?ref='+base.sha);
        const raw=Buffer.from(file.content,'base64');
        requireThat(createHash('sha256').update(raw).digest('hex')===digest,
          'The source has changed. Please ask the editor to check this page.');
        return {path,mode:'100644',type:'blob',content:corrected(raw.toString('utf8'),rows[pid])};
      }));
      const result=await git('/git/trees',{base_tree:base.commit.tree.sha,tree});
      const commit=await git('/git/commits',{message:'Proofread by @'+job.login+' · '+job.pages.join(', '),
        tree:result.sha,parents:[base.sha]});
      await git('/git/refs',{ref:'refs/heads/'+branch,sha:commit.sha});
    }
    const labels=job.pages.map(pid=>book.pages[pid].label);
    const pr=await git('/pulls',{title:'Proofreading · '+labels[0]+(labels.length>1?' and '+(labels.length-1)+' more':''),
      head:branch,base:book.base,body:'Volunteer @'+job.login+' (GitHub ID '+job.uid+'). Review before merging.\n\n'+
        job.pages.map((id,i)=>'- ['+labels[i]+'](https://referenceroom.org/volunteer/'+book.slug+'/pages/'+id+'.jpg)').join('\n')});
    return pr.number;
  }
  return {login,review,propose,repo};
}

module.exports={client,corrected};
