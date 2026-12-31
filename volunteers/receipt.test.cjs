const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const {service}=require('./service.cjs');

class Element {
  children=[];
  append(...items){ this.children.push(...items); }
  replaceChildren(...items){ this.children=items; }
  before(item){ this.previous=item; }
  focus(){}
}

async function render(job,book,login,preview=false) {
  const ids=['account','notice','receipts','status','help'];
  const nodes=Object.fromEntries(ids.map(id=>['#'+id,new Element()]));
  const user=login?{uid:job.uid,login}:null;
  const db={read:async()=>({list:[job]})};
  const books=await service({books:{century:book},db}).catalog(user);
  const context=vm.createContext({
    URLSearchParams,location:{search:preview?'?preview':''},
    sessionStorage:{getItem:()=>login?'example':null},
    document:{querySelector:id=>nodes[id],createElement:()=>new Element()},
    fetch:async()=>({ok:true,json:async()=>({clientId:'app',login,books})})
  });
  vm.runInContext(readFileSync(__dirname+'/volunteer.js','utf8'),context);
  nodes['#books']=new Element();
  if (preview) {
    await vm.runInContext("volunteerDesk.load({site:{volunteer:'century'},desk:{pages:[{}]}})",context);
    return nodes['#status'].previous;
  }
  await vm.runInContext('showBooks()',context);
  return nodes;
}

const job={uid:'123',phase:'accepted',pr:1,pages:['p1']};
const book={title:'Century',repo:'example/book',pages:{p1:{label:'p. 871'}}};
test('signed-in picker and desk show the accepted page and PR',async()=>{
  const picker=await render(job,book,'reader');
  const preview=await render(job,book,'reader',true);
  for(const p of [picker['#receipts'].children[0],preview]) {
    assert.match(p.children[0],/accepted.*p\. 871/);
    assert.equal(p.children[1].href,'https://github.com/example/book/pull/1');
  }
});
test('signed-out tab explains how to see acceptance without revealing a receipt',async()=>{
  const picker=await render(job,book,null);
  assert.equal(picker['#receipts'].children.length,0);
  assert.match(picker['#notice'].textContent,/Sign in here/);
});

module.exports={render};

test('after acceptance, both the picker and an old preview link lead to the next editable page', async()=>{
  for(const preview of [false,true]) {
    const user={uid:'123',login:'reader'};
    let queue={list:[job]};
    const rows=new Map();
    const db={
      read:async key=>structuredClone(key==='queue/century'?queue:rows.get(key)),
      write:async(key,value)=>{
        if(key==='queue/century') queue=structuredClone(value);
        else rows.set(key,structuredClone(value));
        return 'new';
      }
    };
    const edition={...book,open:true,batch:1,pages:{...book.pages,p2:{label:'p. 872'},p3:{label:'p. 873'}}};
    const api=service({books:{century:edition},db,github:{propose:async()=>2,review:async()=>'open'}});
    const elements={};
    for(const id of ['account','notice','receipts','help','status','who','whoName','sendBtn','pagePick']) elements['#'+id]=new Element();
    const location={search:preview?'?preview':'',assign(path){this.path=path;}};
    const context=vm.createContext({
      URLSearchParams,location,sessionStorage:{getItem:()=>'session'},
      Option:class {constructor(label,value){this.label=label;this.value=value;}},
      isDirty:p=>!!context.state.drafts[p.id],isChecked:p=>context.state.inbox[p.id]?.row.status==='checked',
      $:id=>elements[id],confirm:msg=>{assert.match(msg,/p\. 872/);assert.doesNotMatch(msg,/p\. 873/);return true;},
      refreshState:()=>vm.runInContext('volunteerDesk.refresh(state)',context),
      showPage:()=>{},setStatus:(text,kind)=>{if(kind==='warn') assert.fail(text);},
      document:{querySelector:id=>elements[id],createElement:()=>new Element()},
      fetch:async(path,options)=>{
        if(path==='/volunteer-api.json') return {json:async()=>({endpoint:'test'})};
        const data=JSON.parse(options.body);
        if(data.action!=='catalog') return {ok:true,json:()=>api.run(user,data)};
        const books=await api.catalog(user);
        books[0].ready=true;
        return {ok:true,json:async()=>({login:user.login,books})};
      }
    });
    vm.runInContext(readFileSync(__dirname+'/volunteer.js','utf8'),context);
    const load=async()=>{
      context.state={site:{volunteer:'century'},desk:{pages:[{id:'p1'},{id:'p2',label:'p. 872'},{id:'p3',label:'p. 873'}]},inbox:{},drafts:{}};
      await vm.runInContext('volunteerDesk.load(state)',context);
      return context.state;
    };
    let controls;
    if(preview) {
      assert.equal((await load()).desk.pages[0].id,'p1');
      controls=elements['#status'].children;
    } else {
      elements['#books']=new Element();
      await vm.runInContext('showBooks()',context);
      assert.equal(elements['#notice'].textContent,'');
      controls=elements['#books'].children[0].children;
      assert.ok(!controls.some(c=>c.href?.includes('?preview')));
    }
    assert.equal(queue.list.length,1);
    await controls.find(c=>c.textContent==='Get the next page').onclick();
    assert.equal(location.path,'/volunteer/century/desk.html');
    location.search='';
    const desk=await load();
    assert.equal(desk.canPush,true);
    assert.deepEqual(desk.desk.pages,[{id:'p2',label:'p. 872'}]);
    assert.equal(queue.list[0].phase,'accepted');
    const more=elements['#sendBtn'].previous;
    context.refreshState();
    assert.equal(more.hidden,true);
    const row={status:'unchecked',text:'proofread',head:''};
    desk.inbox.p2={row};
    await vm.runInContext("volunteerDesk.save('p2',state.inbox.p2.row)",context);
    context.refreshState();
    assert.equal(more.textContent,'Get another page');
    assert.equal(more.hidden,false);
    await more.onclick();
    assert.equal(elements['#pagePick'].value,'p3');
    assert.equal(more.textContent,'Return unused page');
    assert.equal(elements['#sendBtn'].disabled,false);
    const nav=elements['#status'].previous;
    nav.children.find(c=>c.textContent==='p. 872').onclick();
    assert.equal(elements['#pagePick'].value,'p2');
    if(preview) {
      elements['#pagePick'].value='p3';
      desk.drafts.p3={text:'still typing'};
      context.refreshState();
      assert.equal(elements['#sendBtn'].disabled,false);
      const template=readFileSync(__dirname+'/../src/wikikit/scan/desk_page.html','utf8');
      const send=template.match(/async function send\(\) \{[\s\S]*?\n\}/)[0];
      await vm.runInContext(send+'\nsend()',context);
      assert.equal(desk.drafts.p3.text,'still typing');
      assert.equal(elements['#pagePick'].value,'p3');
      assert.deepEqual(queue.list[1].pages,['p2']);
      assert.deepEqual(queue.list[2].pages,['p3']);
      assert.equal(elements['#sendBtn'].disabled,true);
      continue;
    }
    await more.onclick();
    assert.equal(elements['#pagePick'].value,'p2');
    assert.equal(elements['#sendBtn'].disabled,false);
    assert.equal(desk.inbox.p2.row.text,'proofread');
    await vm.runInContext("volunteerDesk.save('p2',state.inbox.p2.row)",context);
    await vm.runInContext('volunteerDesk.submit()',context);
    context.refreshState();
    assert.equal(elements['#sendBtn'].hidden,true);
    assert.equal(more.hidden,false);
    assert.equal(more.textContent,'Get another page');
    assert.equal(queue.list.length,2);
    await more.onclick();
    assert.equal(elements['#pagePick'].value,'p3');
    assert.equal(queue.list[1].phase,'submitted');
    assert.equal(queue.list[2].phase,'draft');
    assert.equal(Object.keys(desk.inbox).length,0);
  }
});
