const {DynamoDBClient,GetItemCommand,PutItemCommand}=require('@aws-sdk/client-dynamodb');
const {SSMClient,GetParameterCommand}=require('@aws-sdk/client-ssm');
const {randomBytes}=require('node:crypto');
const {createHash}=require('node:crypto');
const {Problem,service,requireThat}=require('./service.cjs');
const {client}=require('./github.cjs');
const books=require('./books.json');
const dynamo=new DynamoDBClient({});
const ssm=new SSMClient({});
const TableName=process.env.TABLE;
const db={
  async read(key) {
    const {Item}=await dynamo.send(new GetItemCommand({TableName,Key:{id:{S:key}},ConsistentRead:true}));
    if(!Item || Number(Item.ttl?.N)<=Date.now()/1000) return null;
    return {...JSON.parse(Item.data.S),version:Item.rev.S};
  },
  async write(key,data,version,ttl) {
    const rev=randomBytes(16).toString('hex');
    const Item={id:{S:key},rev:{S:rev},data:{S:JSON.stringify(data)}};
    if(ttl) Item.ttl={N:String(ttl)};
    try {
      await dynamo.send(new PutItemCommand({TableName,Item,
        ConditionExpression:version?'rev = :rev':'attribute_not_exists(id)',
        ...(version?{ExpressionAttributeValues:{':rev':{S:version}}}:{})}));
    } catch(e) {
      if(e.name==='ConditionalCheckFailedException') throw new Problem('Someone just updated the desk. Please retry.');
      throw e;
    }
    return rev;
  }
};
let app;
const readyUntil=new Map();
async function installed(client,book) {
  if (readyUntil.get(book.repo)>Date.now()) return true;
  try {
    await client.repo(book);
    readyUntil.set(book.repo,Date.now()+300000);
    return true;
  } catch (error) {
    console.warn("Installation unavailable",book.repo,error.name);
    return false;
  }
}
const sessionKey=token=>'session/'+createHash('sha256').update(token).digest('hex');
async function execute(event) {
  // API Gateway wraps all browser requests in a v2 HTTP event. Only an
  // IAM-authorized direct invocation can provide a top-level review job.
  const maintenance=event.task==='reconcile' && !event.requestContext && !event.headers && !event.body;
  let data;
  if(!maintenance) {
    requireThat(event.headers?.origin==='https://referenceroom.org','Invalid origin.',403);
    requireThat(event.headers['content-type']?.startsWith('application/json') && typeof event.body==='string'
      && !event.isBase64Encoded && Buffer.byteLength(event.body)<120000,'Invalid request.',400);
    try { data=JSON.parse(event.body); } catch { throw new Problem('Invalid JSON.',400); }
    requireThat(data && typeof data.action==='string','Missing action.',400);
  }
  if(!app) {
    try {
      const result=await ssm.send(new GetParameterCommand({Name:'/reference-room/volunteers/github',WithDecryption:true}));
      app=JSON.parse(result.Parameter.Value);
    } catch(e) {
      if(e.name!=='ParameterNotFound') throw e;
    }
  }
  const github=client(app);
  const desk=service({books,db,github});
  if(maintenance) return desk.reconcile(event.slug,event.pr);
  const token=event.headers.authorization?.match(/^Bearer ([a-f0-9]{64})$/)?.[1];
  const user=token ? await db.read(sessionKey(token)):null;
  if(data.action==='catalog') {
    const entries=await desk.catalog(user);
    await Promise.all(entries.map(async entry=>{
      entry.ready=!!app && await installed(github,books[entry.slug]);
    }));
    return {clientId:entries.some(entry=>entry.ready)?app.client_id:null,login:user?.login,books:entries};
  }
  if(data.action!=='login') requireThat(user?.uid,'Sign in with GitHub to continue.',401);
  requireThat(app,'Registration is not open yet.',503);
  if(data.action==='login') {
    const identity=await github.login(data.code,data.verifier);
    const session=randomBytes(32).toString('hex');
    await db.write(sessionKey(session),identity,null,Math.floor(Date.now()/1000)+43200);
    return {session};
  }
  if(data.action==='logout') {
    if(user) await db.write(sessionKey(token),{},user.version,1);
    return {};
  }
  if(data.action==='claim' && Object.hasOwn(books,data.slug)){
    requireThat(await installed(github,books[data.slug]),'This desk is temporarily closed.',503);
  }
  return desk.run(user,data);
}
exports.handler=async event=>{
  const reply=(statusCode,value)=>({statusCode,headers:{'content-type':'application/json','cache-control':'no-store'},body:JSON.stringify(value)});
  try {return reply(200,await execute(event));}
  catch(e) {
    if(e instanceof Problem) return reply(e.status,{error:e.message});
    console.error(e.name);
    return reply(500,{error:'The desk is temporarily unavailable. Please retry.'});
  }
};
