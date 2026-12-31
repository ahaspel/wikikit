"""Stage the public volunteer desks under their own prefix on the library CDN."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"src"))
from wikikit.site.hosting import Host, items

TYPES={".jpg":"image/jpeg", ".png":"image/png", ".woff2":"font/woff2", ".txt":"text/plain",
       ".json":"application/json", ".html":"text/html", ".js":"text/javascript"}


def public_files(folder):
    base=folder/"public"
    files={}
    for manifest in folder.glob("*.json"):
        slug=manifest.stem
        if not re.fullmatch("[a-z][a-z0-9-]{1,40}",slug):
            raise ValueError(slug)
        root=base/"volunteer"/slug
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel=path.relative_to(root)
            if path.resolve()!=path or path.suffix not in TYPES or not (
                    str(rel) in ("desk.html","desk_render.js","desk.json","site.json")
                    or rel.parts[0] in ("pages","fonts") and len(rel.parts)==2
                    or rel.parts[0]=="figures" and len(rel.parts)==3 and path.suffix==".png"):
                raise ValueError(f"Unexpected public file {rel}")
            files[path.relative_to(base).as_posix()]=path
    if not files:
        raise ValueError("No desks")
    files["volunteer-api.json"]=base/"volunteer-api.json"
    files["volunteer.js"]=HERE/"volunteer.js"
    files["volunteer.html"]=HERE/"volunteer.html"
    return files


def publish(folder,apply):
    files=public_files(folder.resolve())
    host=Host(False,static_domain='referenceroom.org')
    dist=host.find_distribution()
    host.own(host.s3.get_bucket_tagging(Bucket=host.domain)['TagSet'],host.domain)
    if not dist:
        raise SystemExit("Missing distribution")
    remote={obj["Key"]:obj["ETag"].strip('"') for page in host.s3.get_paginator('list_objects_v2').paginate(
        Bucket=host.domain,Prefix="volunteer") for obj in page.get('Contents',[])}
    changed=[k for k,f in files.items() if hashlib.md5(f.read_bytes(),usedforsecurity=False).hexdigest()!=remote.get(k)]
    print(len(changed),"of",len(files),"files to send")
    if apply and changed:
        for key in changed:
            path=files[key]
            host.s3.put_object(Bucket=host.domain,Key=key,Body=path.read_bytes(),
                               ContentType=TYPES[path.suffix],CacheControl="no-cache")
        host.cf.create_invalidation(DistributionId=dist["Id"],InvalidationBatch={
            "Paths":items(["/volunteer*"]), "CallerReference":uuid.uuid4().hex})


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    publish(args.folder,args.apply)
