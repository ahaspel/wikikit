"""Embedded full-text index for the EPUB's Full-Text Search page.

Article-granularity inverted index: folded term → sorted doc ids, delta+varint
encoded into JS string assets (``fts-data.js``).  AND-of-words queries decode and
intersect posting lists client-side — milliseconds against a ~30MB asset, vs the
reader's minutes-long linear crawl of ~500MB of XHTML.  Set-based (no positions):
the index says WHICH articles hold the words, and PASSAGES_JS then opens those
articles, a few at a time, to show WHERE.  A reader that will not let one page read
another still gets the list of articles.

Terms present in more than DF_CAP articles are dropped from the index and listed
for the page to ignore in queries (ubiquitous words are unsearchable noise but a
double-digit share of the postings).

Encoding: doc-id deltas as little-endian 5-bit varint chunks; each char carries
5 payload bits + a continuation bit selected from a 64-char alphabet that needs
no escaping inside a CDATA JS string.  Posting lists are concatenated in term
order, "|"-separated, parallel to the space-separated sorted term string.
"""
import re

from wikikit.markers import collapse_links, strip_marker_tokens
from wikikit.util.strings import fold_accents, spell_ligatures

DF_CAP_FRACTION = 0.27      # a term in >27% of docs is dropped (unsearchable noise;
                            # at full scale ≈ the measured 10k-doc knee)
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz+*"
_TOK_RE = re.compile(r"[a-z0-9]+")


def fold(s):
    return fold_accents(spell_ligatures(s.lower()))


def tokens(body):
    """Distinct folded search tokens of a raw article body (markers stripped).

    Markers come off BEFORE the fold: marker names are uppercase, and that is what
    distinguishes them from a French quotation or an OCR `«ff»`.  Folding first
    lowercases them away, which is why this used to need its own case-blind
    `«[^»]*»` — a span that ran from one guillemet to the next and, on a split
    marker (`«TITLE:Aardvark«/TITLE»`), ate the payload instead of the delimiter.

    Links collapse to their DISPLAY first: a link's target and filename fields are
    addresses, and stripping only the delimiter indexed `json` and every stable-id
    fragment as a searchable word.
    """
    return set(_TOK_RE.findall(fold(strip_marker_tokens(collapse_links(body)))))


def _varint(n, out):
    while True:
        chunk = n & 0x1F
        n >>= 5
        out.append(_ALPHABET[chunk | (0x20 if n else 0)])
        if not n:
            return


class Collector:
    """Feed one doc at a time (spine order); emit the JS asset at the end."""

    def __init__(self):
        self.docs = []            # [title, href, further files of a split article…] per doc id
        self.by_term = {}         # term -> [doc ids]

    def add(self, title, href, body, more_files=()):
        did = len(self.docs)
        self.docs.append([title, href, *more_files])
        for t in tokens(body):
            self.by_term.setdefault(t, []).append(did)

    def asset_js(self):
        import json
        cap = max(200, int(len(self.docs) * DF_CAP_FRACTION))
        kept = sorted(t for t, ds in self.by_term.items() if len(ds) <= cap)
        dropped = sorted(t for t, ds in self.by_term.items() if len(ds) > cap)
        posts = []
        for t in kept:
            out = []
            prev = -1
            for did in self.by_term[t]:      # already ascending (spine feed order)
                _varint(did - prev - 1, out)
                prev = did
            posts.append("".join(out))
        docs_js = json.dumps(self.docs, ensure_ascii=False).replace("]]>", "]]\\u003e")
        return (f"var FTS_TERMS={json.dumps(' '.join(kept))};\n"
                f"var FTS_POSTS={json.dumps('|'.join(posts))};\n"
                f"var FTS_DROPPED={json.dumps(' '.join(dropped))};\n"
                f"var FTS_DOCS={docs_js};\n")


FOLD_JS = r"""
function ftsFold(s){return String(s||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/æ/g,"ae").replace(/œ/g,"oe");}
"""

DECODER_JS = FOLD_JS + r"""
var FTS_MAP=null;
function ftsInit(){
 if(FTS_MAP)return;
 var terms=FTS_TERMS.split(" ");
 var posts=FTS_POSTS.split("|");
 FTS_MAP={};
 for(var i=0;i<terms.length;i++)FTS_MAP[terms[i]]=posts[i];
 var drop=FTS_DROPPED.split(" ");
 FTS_DROP={};
 for(var j=0;j<drop.length;j++)FTS_DROP[drop[j]]=1;
}
var FTS_DROP={};
var FTS_A="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz+*";
var FTS_V={};for(var _i=0;_i<64;_i++)FTS_V[FTS_A.charAt(_i)]=_i;
var FTS_CACHE={};
function ftsDecode(term){
 if(FTS_CACHE[term])return FTS_CACHE[term];
 var s=FTS_MAP[term];
 if(s===undefined)return null;
 var ids=[],prev=-1,acc=0,shift=0;
 for(var i=0;i<s.length;i++){
  var v=FTS_V[s.charAt(i)];
  acc|=(v&31)<<shift;
  if(v&32){shift+=5;}
  else{prev=prev+acc+1;ids.push(prev);acc=0;shift=0;}
 }
 FTS_CACHE[term]=ids;
 return ids;
}
function ftsQuery(q){
 ftsInit();
 var toks=ftsFold(q).split(/[^a-z0-9]+/).filter(Boolean);
 var need=[],ignored=[];
 for(var i=0;i<toks.length;i++){
  if(FTS_DROP[toks[i]]){ignored.push(toks[i]);continue;}
  if(need.indexOf(toks[i])===-1)need.push(toks[i]);
 }
 if(!need.length)return {docs:[],ignored:ignored,empty:!toks.length};
 var lists=[];
 for(var k=0;k<need.length;k++){
  var l=ftsDecode(need[k]);
  if(!l)return {docs:[],ignored:ignored,miss:need[k]};
  lists.push(l);
 }
 lists.sort(function(a,b){return a.length-b.length;});
 var cur=lists[0];
 for(var m=1;m<lists.length;m++){
  var nx=lists[m],out=[],a=0,b=0;
  while(a<cur.length&&b<nx.length){
   if(cur[a]===nx[b]){out.push(cur[a]);a++;b++;}
   else if(cur[a]<nx[b])a++;else b++;
  }
  cur=out;
  if(!cur.length)break;
 }
 return {docs:cur,ignored:ignored,terms:need};
}
"""


#: Where in an article the words are.  `ftsPassages(cards, query, terms)` takes the
#: article's elements and answers [{id, card, html, kind}], in reading order: the blocks
#: that hold the whole query as typed ("phrase"); failing any, those that hold every
#: word close together ("all"); failing those, the first block for each word ("some").
PASSAGES_JS = r"""
var FTS_BLOCK={p:1,li:1,tr:1,h2:1,h3:1,h4:1,h5:1,h6:1,div:1,blockquote:1,caption:1,figcaption:1,dt:1,dd:1,aside:1};
function ftsEsc(s){return s.replace(/&/g,"&amp;").replace(/</g,"&lt;");}
// Text that stands in no paragraph of its own is linked to the block just before it.
function ftsBlocks(card,ci){
 var out=[],at={};
 function own(key){if(at[key]===undefined){at[key]=out.length;out.push({id:key.split("~").pop(),card:ci,text:""});}return out[at[key]];}
 (function walk(node,base){
  var id=base;
  for(var c=node.firstChild;c;c=c.nextSibling){
   if(c.nodeType===3){if(id)own(id).text+=c.nodeValue;continue;}
   if(c.nodeType!==1)continue;
   var tag=String(c.localName||c.nodeName).toLowerCase(),cls=" "+(c.getAttribute("class")||"")+" ";
   if(tag==="svg"||tag==="script"||tag==="style"||tag==="h1"||/ (contributors|topic-refs|page-marker) /.test(cls))continue;
   if(node===card&&tag==="div"&&cls==="  ")continue;      /* "vol. 1, p. 5 · 19 words" */
   var block=FTS_BLOCK[tag],cid=(block&&c.getAttribute("id"))||id;
   if((block||tag==="td"||tag==="th"||tag==="br")&&id&&at[id]!==undefined)out[at[id]].text+=" ";
   walk(c,cid);
   if(block&&cid!==id&&base)id=base+"~"+cid;
  }
 })(card,"");
 return out;
}
function ftsMark(text,terms,phrase){
 var f="",at=[];
 for(var i=0;i<text.length;i++){var g=ftsFold(text.charAt(i));for(var j=0;j<g.length;j++){f+=g.charAt(j);at.push(i);}}
 at.push(text.length);
 function find(re){var r=[],m;while((m=re.exec(f))){r.push([at[m.index+m[1].length],at[m.index+m[0].length-1]+1,m.index]);re.lastIndex=m.index+m[0].length;}return r;}
 var ph=phrase?find(new RegExp("(^|[^a-z0-9])"+phrase+"(?![a-z0-9])","g")):[];
 var spots=[],seen={},n=0;
 for(var k=0;k<terms.length;k++){
  var r=find(new RegExp("(^|[^a-z0-9])"+terms[k]+"(?![a-z0-9])","g"));
  if(r.length)n++;
  for(var q=0;q<r.length;q++)spots.push([r[q][0],r[q][1],k]);
 }
 spots.sort(function(a,b){return a[0]-b[0];});
 return {phrases:ph,spots:spots,n:n};
}
function ftsClosest(spots,n){
 var best=null,have={},c=0,lo=0;
 for(var hi=0;hi<spots.length;hi++){
  if(!have[spots[hi][2]])c++;
  have[spots[hi][2]]=(have[spots[hi][2]]||0)+1;
  while(c===n){
   var w=spots[hi][1]-spots[lo][0];
   if(!best||w<best[2])best=[spots[lo][0],spots[hi][1],w];
   if(!--have[spots[lo][2]])c--;
   lo++;
  }
 }
 return best;
}
function ftsSnippet(text,from,to,bold){
 var PAD=70;
 var a=Math.max(0,from-PAD),b=Math.min(text.length,to+PAD);
 if(a>0){while(a<from&&!/\s/.test(text.charAt(a)))a++;}
 if(b<text.length){while(b>to&&!/\s/.test(text.charAt(b)))b--;}
 var h="",p=a;
 for(var i=0;i<bold.length;i++){
  var s=bold[i];
  if(s[0]<p||s[1]>b)continue;
  h+=ftsEsc(text.slice(p,s[0]))+"<b>"+ftsEsc(text.slice(s[0],s[1]))+"</b>";p=s[1];
 }
 return (a>0?"\u2026":"")+(h+ftsEsc(text.slice(p,b))).replace(/\s+/g," ").replace(/^ | $/g,"")+(b<text.length?"\u2026":"");
}
function ftsPassages(cards,query,terms){
 var words=ftsFold(query).split(/[^a-z0-9]+/).filter(Boolean);
 var phrase=words.length>1?words.join("[^a-z0-9]+"):"";
 var ph=[],all=[],some=[],met={},NEAR=240;
 for(var c=0;c<cards.length;c++){
  var bs=ftsBlocks(cards[c],c);
  for(var i=0;i<bs.length;i++){
   var b=bs[i],m=ftsMark(b.text,terms,phrase),k;
   for(k=0;k<m.phrases.length;k++)
    ph.push({id:b.id,card:c,kind:"phrase",html:ftsSnippet(b.text,m.phrases[k][0],m.phrases[k][1],m.phrases)});
   var near=terms.length>1&&m.n===terms.length?ftsClosest(m.spots,m.n):null;
   if(m.n&&(terms.length===1||(near&&near[2]<=NEAR))){
    var spans=near?[near]:m.spots;
    for(k=0;k<spans.length;k++)
     all.push({id:b.id,card:c,kind:"all",html:ftsSnippet(b.text,spans[k][0],spans[k][1],m.spots)});
   }else for(k=0;k<m.spots.length;k++){
    var s=m.spots[k];
    if(!met[s[2]]){met[s[2]]=1;some.push({id:b.id,card:c,kind:"some",html:ftsSnippet(b.text,s[0],s[1],m.spots)});}
   }
  }
 }
 return ph.length?ph:all.length?all:some;
}
"""


#: The page's side of it: under each title listed, its passages, ten articles at a time.
#: Starts once typing pauses, and stops when the query changes.
SHOW_JS = r"""
var SHOW_RUN=0,SHOW_TIMER=null,SHOW_FILES={},SHOW_KEEP=[];
function showStop(){SHOW_RUN++;if(SHOW_TIMER)clearTimeout(SHOW_TIMER);}
function showFile(name,then){
 if(SHOW_FILES[name])return then(SHOW_FILES[name]);
 var x=new XMLHttpRequest(),done=false;
 function end(doc){
  if(done)return;done=true;
  if(doc){SHOW_FILES[name]=doc;SHOW_KEEP.push(name);if(SHOW_KEEP.length>12)delete SHOW_FILES[SHOW_KEEP.shift()];}
  then(doc);
 }
 try{
  x.open("GET",name);
  x.onload=function(){
   try{var d=new DOMParser().parseFromString(x.responseText,"application/xhtml+xml");
    end(d.getElementsByTagName("parsererror").length?null:d);}catch(e){end(null);}
  };
  x.onerror=function(){end(null);};
  x.send();
 }catch(e){end(null);}
}
function showCards(doc,anchor){
 var out=[],ds=doc.getElementsByTagName("div");
 for(var i=0;i<ds.length;i++)
  if(ds[i].getAttribute("id")===anchor||ds[i].getAttribute("data-of")===anchor)out.push(ds[i]);
 return out;
}
function showLine(p,file){return '<p><a href="'+file+"#"+p.id+'">'+p.html+"</a></p>";}
function showInto(box,found,files){
 var FEW=3,h="";
 for(var i=0;i<Math.min(FEW,found.length);i++)h+=showLine(found[i],files[found[i].card]);
 if(found.length>FEW)h+='<p><a href="#" class="more">'+(found.length-FEW)+" more</a></p>";
 box.innerHTML=h;
 var more=box.querySelector(".more");
 if(more)more.addEventListener("click",function(e){
  e.preventDefault();
  box.innerHTML=found.map(function(p){return showLine(p,files[p.card]);}).join("");
 });
}
// What was searched for goes with the reader to the article, which marks it (FOUND_JS).
// Taken at the window, and at the press, because a reading app may keep the click.
["pointerdown","keydown","click"].forEach(function(on){window.addEventListener(on,function(e){
 var a=e.target&&e.target.closest?e.target.closest("#results li>a, #results .passages a"):null;
 if(!a||a.className==="more"||(on==="keydown"&&e.key!=="Enter"))return;
 var li=a.closest("li"),to=li.querySelector("a").getAttribute("href").split("#")[1];
 try{localStorage.setItem(KEPT+"-found",JSON.stringify({article:to,query:SHOW_LAST[0],terms:SHOW_LAST[1],at:Date.now()}));}catch(x){}
},true);});
var SHOW_LAST=["",[]];
function showPassages(docs,query,terms){
 SHOW_LAST=[query,terms];
 var run=SHOW_RUN,boxes=document.querySelectorAll("#results .passages"),BATCH=10;
 function article(i,stop){
  if(run!==SHOW_RUN)return;
  if(i>=docs.length)return;
  if(i===stop)return offer(i);
  var d=docs[i],at=d[1].split("#"),files=[at[0]].concat(d.slice(2)),cards=[],from=[];
  (function next(k){
   if(run!==SHOW_RUN)return;
   if(k===files.length){
    if(cards.length)showInto(boxes[i],ftsPassages(cards,query,terms),from);
    setTimeout(function(){article(i+1,stop);},0);
    return;
   }
   showFile(files[k],function(doc){
    if(doc)showCards(doc,at[1]).forEach(function(c){cards.push(c);from.push(files[k]);});
    next(k+1);
   });
  })(0);
 }
 function offer(i){
  var a=document.createElement("a");
  a.setAttribute("href","#");a.className="more";a.textContent="Show the passages in the next articles";
  a.addEventListener("click",function(e){e.preventDefault();a.parentNode.removeChild(a);article(i,i+BATCH);});
  boxes[i].appendChild(a);
 }
 SHOW_TIMER=setTimeout(function(){article(0,BATCH);},350);
}
"""


#: On every article page: marks, throughout the article, what was searched for, when the
#: reader has come from the search page within ten minutes: the query as typed if
#: the article has it, else each of its words.  The marks are the browser's (CSS custom
#: highlights), so the page's own markup is untouched and nothing is lost without them.
FOUND_JS = FOLD_JS + r"""
function foundRanges(cards,query,terms){
 var f="",at=[];
 function put(s,node,i){for(var j=0;j<s.length;j++){f+=s.charAt(j);at.push([node,i]);}}
 function walk(n){
  for(var c=n.firstChild;c;c=c.nextSibling){
   if(c.nodeType===3){for(var i=0;i<c.nodeValue.length;i++)put(ftsFold(c.nodeValue.charAt(i)),c,i);continue;}
   if(c.nodeType!==1)continue;
   var tag=String(c.localName).toLowerCase(),block=/^(p|li|td|th|tr|h[1-6]|div|br|blockquote|caption|figcaption|dt|dd|aside)$/.test(tag);
   if(tag==="svg"||tag==="script"||tag==="style")continue;
   if(block)put(tag==="br"?" ":"\u0001",null,0);      // no phrase runs from one block to the next
   walk(c);
   if(block)put(tag==="br"?" ":"\u0001",null,0);      // no phrase runs from one block to the next
  }
 }
 cards.forEach(walk);
 function find(re){
  var out=[],m;
  while((m=re.exec(f))){
   var a=at[m.index+m[1].length],b=at[m.index+m[0].length-1];
   out.push([a[0],a[1],b[0],b[1]+1]);re.lastIndex=m.index+m[0].length;
  }
  return out;
 }
 function word(w){return find(new RegExp("(^|[^a-z0-9])"+w+"(?![a-z0-9])","g"));}
 var words=ftsFold(query).split(/[^a-z0-9]+/).filter(Boolean);
 var whole=words.length?word(words.join("[^a-z0-9\\u0001]+")):[];
 return whole.length?whole:terms.reduce(function(all,t){return all.concat(word(t));},[]);
}
function foundMark(key){
 var q=null;
 try{q=JSON.parse(localStorage.getItem(key));}catch(e){}
 if(!q||Date.now()-q.at>600000||!window.CSS||!CSS.highlights||!window.Highlight)return;
 var cards=Array.prototype.filter.call(document.getElementsByTagName("div"),function(d){
  return d.getAttribute("id")===q.article||d.getAttribute("data-of")===q.article;});
 if(!cards.length)return;
 var h=new Highlight();
 foundRanges(cards,q.query,q.terms).forEach(function(r){
  var g=document.createRange();g.setStart(r[0],r[1]);g.setEnd(r[2],r[3]);h.add(g);});
 CSS.highlights.set("found",h);
 var s=document.createElement("style");
 s.textContent="::highlight(found){background-color:#ffe066;color:#000;}";
 document.head.appendChild(s);
}
"""
