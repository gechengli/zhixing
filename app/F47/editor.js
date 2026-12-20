const tokenize=/\/\*[\s\S]*?(?:\*\/|$)|\/\/[^\n]*|#[^\n]*|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?|\b(?:auto|int|long|char|unsigned|short|float|double|bool|string|String|void|if|else|elif|switch|do|for|while|break|continue|case|return|struct|class|public|private|static|const|typedef|enum|using|namespace|include|def|import|from|as|in|new|var|let|function|true|false|True|False|None|null|try|except|catch|throw|throws|pass|and|or|not|sizeof)\b|\b(?:0x[\da-fA-F]+|\d+(?:\.\d*)?)\b|\b[a-zA-Z_]\w*(?=\s*\()/g;
function highlight(s,lang){
 let out='',p=0;
 if(s.length>85000)return esc(s);
 tokenize.lastIndex=0;
 for(let m of s.matchAll(tokenize)){
  let t=m[0],style=t.startsWith('/')?'comment':t[0]==='#'?(lang==='py'?'comment':'directive'):/^["']/.test(t)?'str':/^\d/.test(t)?'number':/^\s*\(/.test(s.slice(m.index+t.length,m.index+t.length+50))?'func':'keyword';
  out+=esc(s.slice(p,m.index))+'<span class="'+style+'">'+esc(t)+'</span>';p=m.index+t.length
 }
 return out+esc(s.slice(p))
}
function caret(){
 let c=$('code');if(!c)return;
 let text=c.value.slice(0,c.selectionDirection==='backward'?c.selectionStart:c.selectionEnd),n=text.split('\n').length;
 $('position').textContent='行 '+n+'，列 '+(text.length-text.lastIndexOf('\n'));
 $('activeLine').style.transform='translateY('+((n-1)*24+6-c.scrollTop)+'px)';
 $('lines').style.transform='translateY('+(-c.scrollTop)+'px)';
 $('paint').style.transform='translate('+(-c.scrollLeft)+'px,'+(-c.scrollTop)+'px)'
}
function lines(){
 let c=$('code');if(!c)return;
 $('lines').textContent=Array.from({length:c.value.split('\n').length},(_,i)=>i+1).join('\n');
 $('paint').innerHTML=highlight(c.value,'c')+'\n';caret()
}
// Scan only to the caret. Keep strings and comments out of the delimiter stack.
// C++ raw literals may contain quotes, backslashes and newlines.
const cppRawStart=/(?:u8|u|U|L)?R"([^\s()\\]{0,16})\(/y;
function scanCode(s,end,lang){
 const py=lang==='py',js=lang==='js',cpp=lang==='cpp',stack=[];
 let quote='',qStart=-1,block=false,comment=false,escaped=false,mask='',reClass=false;
 const opens='([{',closes=')]}';
 for(let i=0;i<end;i++){
  const x=s[i],y=i+1<end?s[i+1]:'';
  if(comment){
   if(x==='\n'&&(py||js||s[i-1]!=='\\')){comment=false;mask=''}
   continue
  }
  if(block){
   if(x==='*'&&y==='/'){block=false;i++}
   if(x==='\n')mask='';
   continue
  }
  if(quote){
   if(x==='\\'){if(i+1===end)escaped=true;i++;continue}
   if(quote==='/'&&x==='[')reClass=true;
   if(quote==='/'&&x===']')reClass=false;
   if(!reClass&&i+quote.length<=end&&s.startsWith(quote,i)){i+=quote.length-1;quote='';continue}
   if(x==='\n'){
    if(quote.length===1&&quote!=='`'){quote='';reClass=false}
    mask=''
   }
   continue
  }
  if(x==='\n'){mask='';continue}
  if(py?x==='#':x==='/'&&y==='/'){comment=true;continue}
  if(!py&&x==='/'&&y==='*'){block=true;mask+=' ';i++;continue}
  if(cpp&&x==="'"&&/[0-9a-fA-F]/.test(s[i-1]||'')&&/[\da-fA-F]/.test(y))continue;
  if(cpp&&'RuUL'.includes(x)&&!/\w/.test(s[i-1]||'')){
   cppRawStart.lastIndex=i;
   const raw=cppRawStart.exec(s);
   if(raw&&cppRawStart.lastIndex<=end){
    const stop=')'+raw[1]+'"',pos=s.indexOf(stop,cppRawStart.lastIndex);
    qStart=i;mask+='S';
    if(pos<0||pos+stop.length>end){quote=stop;break}
    i=pos+stop.length-1;continue
   }
  }
  const regex=js&&x==='/'&&/(?:^|[({[=,:;!?&|]|\b(?:return|throw|case))\s*$/.test(mask);
  if(x==='"'||x==="'"||js&&x==='`'||regex){
   qStart=i;quote=x;mask+='S';
   if((py||lang==='java'&&x==='"')&&i+3<=end&&s.startsWith(x.repeat(3),i)){quote=x.repeat(3);i+=2}
   continue
  }
  if(opens.includes(x))stack.push({ch:x,close:closes[opens.indexOf(x)],pos:i});
  else if(closes.includes(x)&&stack.at(-1)?.close===x)stack.pop();
  mask+=x
 }
 return {plain:!comment&&!block&&!quote,quote,qStart,escaped,comment,block,mask,top:stack.at(-1)}
}
function pythonSuite(st){
 if(st.quote||st.block||st.top)return false;
 const line=st.mask.trim();
 if(!line.endsWith(':'))return false;
 const h=line.slice(0,-1).trim();
 if(/^(else|try|finally|except)$/.test(h))return true;
 if(/^(async\s+)?def\s+[^\s(]+\s*\(.*\)\s*(?:->.+)?$/u.test(h))return true;
 if(/^class\s+[\p{L}_][\p{L}\p{N}_]*(?:\s*\(.*\))?$/u.test(h))return true;
 if(/^(?:async\s+)?for\b.+\bin\b.+/.test(h))return true;
 return /^(?:if|elif|while|(?:async\s+)?with|match|case|except\*?)(?:\s+|(?=\())(?![=:])\S.*$/.test(h)
}
function bindSmartCode(c,lang){
 const BOX=$('editPrefs'),pair=$('autoPair'),indent=$('smartIndent');
 pair.checked=state.editorPrefs?.pair!==false;
 indent.checked=state.editorPrefs?.indent!==false;
 pair.onchange=indent.onchange=()=>{state.editorPrefs={...state.editorPrefs,pair:pair.checked,indent:indent.checked};save()};
 BOX.onfocusout=e=>{if(e.relatedTarget&&!BOX.contains(e.relatedTarget))BOX.open=false};
 c.onfocus=()=>BOX.open=false;
 BOX.onkeydown=e=>{if(e.key==='Escape'){BOX.open=false;c.focus()}};
 const pairs={'(':')','[':']','{':'}','"':'"',"'":"'"};
 if(lang==='js')pairs['`']='`';
 const pad='    ',rowAt=(s,x)=>x<=0?0:s.lastIndexOf('\n',x-1)+1;
 let composing=false,tabOut=false;
 c.addEventListener('compositionstart',()=>{composing=true;$('codeLayer').classList.add('composing')});
 c.addEventListener('compositionend',()=>{composing=false;$('codeLayer').classList.remove('composing');lines()});
 c.onkeyup=c.onclick=c.onselect=caret;
 // Blink can coalesce insertText with preceding typing. Moving the selection
 // away and back closes that undo group without rewriting the textarea value.
 function select(a,b=a,dir='none'){
  c.setSelectionRange(a,b,dir);caret()
 }
 function boundary(a,b,dir){
  if(c.value.length){let n=a>0?a-1:1;c.setSelectionRange(n,n)}
  c.setSelectionRange(a,b,dir)
 }
 function replace(start,end,text,a,b=a,dir='none'){
  const prev=c.value,expected=prev.slice(0,start)+text+prev.slice(end);
  if(expected.length>c.maxLength){notice('编辑后超出代码长度上限。');return}
  if(expected===prev){select(a,b,dir);return}
  boundary(start,end,'forward');
  if(typeof document.execCommand==='function')document.execCommand(text?'insertText':'delete',false,text);
  if(c.value===prev){
   c.setRangeText(text,start,end,'end');
   c.dispatchEvent(new Event('input',{bubbles:true}))
  }
  boundary(a,b,dir);caret();
  const y=(c.value.slice(0,dir==='backward'?a:b).split('\n').length-1)*24+6;
  if(y<c.scrollTop)c.scrollTop=y-6;
  else if(y+24>c.scrollTop+c.clientHeight)c.scrollTop=y+30-c.clientHeight;
  caret()
 }
 // Insert only the suffix so native undo retains the original caret.
 c.insertCompletion=(at,suffix)=>replace(at,at,suffix,at+suffix.length);
 function tab(s,a,b,back,dir){
  if(a===b&&!back){replace(a,b,pad,a+4);return}
  const start=rowAt(s,a),last=a!==b&&s[b-1]==='\n'?b-1:b;
  let end=s.indexOf('\n',last);if(end===-1)end=s.length;
  const parts=s.slice(start,end).split('\n');
  let first=0,delta=0,final=0;
  const value=parts.map((line,i)=>{
   const cut=back?(line.match(/^(?:\t| {1,4})/)?.[0].length||0):0;
   const diff=back?-cut:4;
   if(!i)first=diff;
   delta+=diff;
   if(i===parts.length-1)final=diff;
   return back?line.slice(cut):pad+line
  }).join('\n');
  const newA=Math.max(start,a+first);
  const newB=a===b?newA:Math.max(newA,last===b?Math.max(b+delta,rowAt(s,last)+delta-final):b+delta);
  replace(start,end,value,newA,newB,dir)
 }
 c.onkeydown=e=>{
  if(c.readOnly||composing||e.isComposing||e.keyCode===229||e.defaultPrevented)return;
  const key=e.key;
  if(key==='Escape'){tabOut=true;return}
  const escapeTab=tabOut;tabOut=false;
  if((e.ctrlKey||e.metaKey)&&key==='Enter'&&!e.altKey){e.preventDefault();saveNow();return}
  if(e.ctrlKey||e.altKey||e.metaKey)return;
  const s=c.value,a=c.selectionStart,b=c.selectionEnd,dir=c.selectionDirection;
  if(key==='Tab'){if(!escapeTab){e.preventDefault();tab(s,a,b,e.shiftKey,dir)}return}
  if(!['Enter','Backspace','(',')','[',']','{','}',"'",'"','`'].includes(key))return;
  const open=pairs[key],next=s[a],prev=s[a-1],begin=a===0?0:rowAt(s,a);
  if(a!==b&&open&&pair.checked){
   e.preventDefault();replace(a,b,key+s.slice(a,b)+open,a+1,b+1,dir);return
  }
  const st=scanCode(s,a,lang),left=s.slice(begin,a),space=left.match(/^[\t ]*/)[0];
  const slash=(left.match(/\\+$/)?.[0].length||0)%2===1;
  if(key==='Enter'){
   if(!indent.checked)return;
   let extra=false,split=false,right=b;
   if(lang==='py')extra=pythonSuite(st);
   else if(st.plain&&st.top?.ch==='{'&&st.mask.trimEnd().endsWith('{')){
    extra=true;right=b+(s.slice(b).match(/^[ \t]*/)[0].length);
    split=s[right]==='}'
   }
   const lead='\n'+space+(extra?pad:'');
   e.preventDefault();replace(a,right,lead+(split?'\n'+space:''),a+lead.length);return
  }
  if(a!==b)return;
  const quoted=st.quote===next&&st.quote.length===1&&!st.escaped;
  const balanced=st.plain&&st.top?.close===next&&!slash;
  if(pair.checked&&key==='Backspace'&&next&&pairs[prev]===next&&
      (quoted&&st.qStart===a-1||balanced&&st.top?.pos===a-1)){
   e.preventDefault();replace(a-1,a+1,'',a-1);return
  }
  if(key==='Backspace')return;
  if(key==='}'&&indent.checked&&lang!=='py'&&st.plain&&st.top?.ch==='{'&&left===space){
   const base=s.slice(st.top.pos===0?0:rowAt(s,st.top.pos),st.top.pos).match(/^[\t ]*/)[0];
   if(space.length>base.length){
    e.preventDefault();const dest=begin+base.length+1;
    replace(begin,a+Number(next==='}'&&pair.checked),base+'}',dest);return
   }
  }
  if(!pair.checked)return;
  if(next===key&&(quoted||balanced)){e.preventDefault();select(a+1);return}
  if(!open||!st.plain||slash)return;
  if(next&&!/[\s,;:)\]}]/.test(next))return;
  if(open===key){
   if((lang==='cpp'||lang==='java')&&key==="'"&&/\d/.test(prev||''))return;
   if(lang==='py'&&left.endsWith(key.repeat(2)))return;
   if(lang==='js'&&/[\w$]/.test(prev||'')&&key!=='`')return
  }
  e.preventDefault();replace(a,b,key+open,a+1)
 }
}


function manualEntry(c){
 function reject(e){e.preventDefault();e.stopImmediatePropagation();notice('手写练习：代码区不接受粘贴或拖放。')}
 for(const event of ['paste','drop'])c.addEventListener(event,reject,true);
 c.addEventListener('dragover',e=>e.preventDefault(),true);
 c.addEventListener('beforeinput',e=>{
  if(/^insertFrom(?:Paste|Drop)/.test(e.inputType))reject(e)
 },true);
 c.addEventListener('keydown',e=>{
  if(!e.isComposing&&e.keyCode!==229&&(e.ctrlKey||e.metaKey)&&!e.altKey&&e.key.toLowerCase()==='v')reject(e)
 },true)
}


