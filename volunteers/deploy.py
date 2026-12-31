"""Package a private assignment table, GitHub bridge and rate-limited HTTPS endpoint."""
import argparse
import json
from pathlib import Path
import subprocess
import boto3
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
NAME = 'reference-room-volunteers'


def bundle(books):
    # CloudFormation can ship small CommonJS handlers inline.
    src = "const files={'./books.json':"+json.dumps(books,ensure_ascii=False)+"};\n"
    for module in ['service','github','handler']:
        code = (HERE/(module+'.cjs')).read_text(encoding='utf8')
        src += "files['./"+module+".cjs']=((require)=>{const module={exports:{}};const exports=module.exports;\n"
        src += code+"\nreturn module.exports;})(id=>files[id]??require(id));\n"
    src += "exports.handler=files['./handler.cjs'].handler;\n"
    subprocess.run(['node','--check'],input=src.encode(),check=True)
    return src


def template(books):
    resources={}
    def add(key,kind,**props):
        resources[key]=dict(Type='AWS::'+kind,Properties=props)
        return {'Ref':key}
    def arn(key):
        return {'Fn::GetAtt':[key,'Arn']}
    def sub(value):
        return {'Fn::Sub':value}
    table=add('Store','DynamoDB::Table',BillingMode='PAY_PER_REQUEST',
              AttributeDefinitions=[dict(AttributeName='id',AttributeType='S')],
              KeySchema=[dict(AttributeName='id',KeyType='HASH')],
              TimeToLiveSpecification=dict(AttributeName='ttl',Enabled=True))
    resources['Store'].update(DeletionPolicy='Retain',UpdateReplacePolicy='Retain')
    add('Logs','Logs::LogGroup',LogGroupName='/aws/lambda/'+NAME,RetentionInDays=14)
    def allow(resource,*actions):
        return dict(Effect='Allow',Resource=resource,Action=list(actions))
    add('Role','IAM::Role',AssumeRolePolicyDocument={
        'Version':'2012-10-17','Statement':[dict(Effect='Allow',Principal={'Service':'lambda.amazonaws.com'},Action='sts:AssumeRole')]},
        Policies=[dict(PolicyName='Desk',PolicyDocument={'Version':'2012-10-17','Statement':[
            allow(arn('Store'),'dynamodb:GetItem','dynamodb:PutItem'),
            allow(arn('Logs'),'logs:CreateLogStream','logs:PutLogEvents'),
            allow(sub('arn:aws:ssm:${AWS::Region}:${AWS::AccountId}:parameter/reference-room/volunteers/github'),'ssm:GetParameter')]})])
    fn=add('Desk','Lambda::Function',FunctionName=NAME,Runtime='nodejs22.x',Role=arn('Role'),
           Handler='index.handler',Timeout=28,MemorySize=256,Environment={'Variables':{'TABLE':table}},
           Code={'ZipFile':bundle(books)})
    api=add('Api','ApiGatewayV2::Api',ProtocolType='HTTP',Name=NAME,
            CorsConfiguration=dict(AllowOrigins=['https://referenceroom.org'],AllowMethods=['POST'],
                                   AllowHeaders=['Content-Type','Authorization'],MaxAge=600))
    add('Invoke','Lambda::Permission',FunctionName=fn,Action='lambda:InvokeFunction',Principal='apigateway.amazonaws.com',
        SourceArn=sub('arn:aws:execute-api:${AWS::Region}:${AWS::AccountId}:${Api}/*/POST/desk'))
    add('Integration','ApiGatewayV2::Integration',ApiId=api,IntegrationType='AWS_PROXY',
        IntegrationUri=arn('Desk'),PayloadFormatVersion='2.0')
    add('Route','ApiGatewayV2::Route',ApiId=api,RouteKey='POST /desk',Target=sub('integrations/${Integration}'))
    add('Stage','ApiGatewayV2::Stage',ApiId=api,StageName='$default',AutoDeploy=True,
        DefaultRouteSettings={'ThrottlingBurstLimit':40,'ThrottlingRateLimit':15})
    return {'Resources':resources,'Outputs':{'Endpoint':{'Value':sub('https://${Api}.execute-api.${AWS::Region}.amazonaws.com/desk')}}}


def deploy(folder,apply):
    books={f.stem:{'slug':f.stem,**json.loads(f.read_text(encoding='utf8'))} for f in folder.glob('*.json')}
    if not books or any(not b.get('pages') for b in books.values()):
        raise SystemExit('Build the desks first')
    body=json.dumps(template(books),separators=(',',':'),ensure_ascii=False)
    print('Books:',list(books),'template bytes:',len(body.encode()),flush=True)
    if not apply:
        return
    cf=boto3.client('cloudformation',region_name='us-east-1')
    params=dict(StackName=NAME,TemplateBody=body,Capabilities=['CAPABILITY_IAM'])
    try:
        cf.describe_stacks(StackName=NAME)
    except ClientError as e:
        if 'does not exist' not in str(e):
            raise
        cf.create_stack(**params,Tags=[dict(Key='project',Value=NAME)])
        cf.get_waiter('stack_create_complete').wait(StackName=NAME,WaiterConfig={'Delay':6})
    else:
        try:
            cf.update_stack(**params)
            cf.get_waiter('stack_update_complete').wait(StackName=NAME,WaiterConfig={'Delay':6})
        except ClientError as e:
            if 'No updates are to be performed' not in str(e):
                raise
    endpoint=cf.describe_stacks(StackName=NAME)['Stacks'][0]['Outputs'][0]['OutputValue']
    (folder/'public'/'volunteer-api.json').write_text(json.dumps(dict(endpoint=endpoint)))
    print(endpoint)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    deploy(args.folder,args.apply)
