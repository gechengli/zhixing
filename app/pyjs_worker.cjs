'use strict'
const fs=require('fs'), path=require('path'), root=path.join(__dirname,'semantic_vendor','ts','lib')
const ts=require(path.join(root,'typescript.js')), file='/private/editor.js'
const docs=new Map()
for(const f of fs.readdirSync(root)) if(/^lib\..+\.d\.ts$/.test(f))
  docs.set('/private/'+f,ts.ScriptSnapshot.fromString(fs.readFileSync(path.join(root,f),'utf8')))
let version=0, last=null
const service=ts.createLanguageService({
  getCompilationSettings:()=>({allowJs:true,checkJs:true,target:ts.ScriptTarget.ES2023,noResolve:true,types:[],allowNonTsExtensions:true}),
  getDefaultLibFileName:()=>'/private/lib.es2023.d.ts',
  getScriptFileNames:()=>[file,...Array.from(docs.keys()).filter(f=>/lib\.(es5|es20(1[5-9]|2[0-3])|dom|decorators)\./.test(f) && !f.includes('.full.'))],
  getScriptVersion:f=>String(f===file?version:0),
  getScriptSnapshot:f=>docs.get(f), getCurrentDirectory:()=>'/private',
  fileExists:f=>docs.has(f), readFile:f=>docs.get(f)?.getText(0,docs.get(f).getLength()),
  readDirectory:()=>[], directoryExists:f=>f==='/private', resolveModuleNames:n=>n.map(()=>undefined)
})
const display=ts.displayPartsToString
function run({code,line,column,op}){
  if(code!==last){version++;last=code;docs.set(file,ts.ScriptSnapshot.fromString(code))}
  const source=service.getProgram().getSourceFile(file)
  const pos=source.getPositionOfLineAndCharacter(line,column)
  if((op==='complete'||op==='signature') && (ts.isInComment(source,pos)||ts.isInString(source,pos)))
    return {suppressed:true}
  const loc=i=>source.getLineAndCharacterOfPosition(i)
  const range=s=>({start:loc(s.start),end:loc(s.start+s.length)})
  if(op==='complete'){
    const info=service.getCompletionsAtPosition(file,pos,{includeCompletionsForModuleExports:false})
    const prefix=code.slice(0,pos).match(/[\p{ID_Continue}$]*$/u)[0]
    const span={start:pos-prefix.length,length:prefix.length+code.slice(pos).match(/^[\p{ID_Continue}$]*/u)[0].length}
    const local=new Set(info?.isMemberCompletion ? [] : service.getProgram().getTypeChecker().getSymbolsInScope(
      ts.getTokenAtPosition(source,pos),ts.SymbolFlags.Value
    ).filter(symbol=>symbol.declarations?.some(d=>d.getSourceFile()===source)).map(s=>s.name))
    const entries=(info?.entries||[]).filter(e=>!e.source && e.name.toLowerCase().startsWith(prefix.toLowerCase()))
      .sort((a,b)=>Number(local.has(b.name))-Number(local.has(a.name))||a.sortText.localeCompare(b.sortText)||a.name.localeCompare(b.name))
    return {items:entries.slice(0,100).map((e,i)=>{
      const d=i<48?service.getCompletionEntryDetails(file,pos,e.name,{},undefined,{},undefined):null
      return {label:e.name,kind:e.kind,insertText:e.insertText||e.name,detail:display(d?.displayParts).slice(0,500)||e.kind,range:range(e.replacementSpan||span)}
    })}
  }
  if(op==='hover'){
    const h=service.getQuickInfoAtPosition(file,pos)
    return {hover:h?{contents:[display(h.displayParts),display(h.documentation)].join('\n').trim().slice(0,1500),range:range(h.textSpan)}:null}
  }
  if(op==='definition'){
    const d=service.getDefinitionAtPosition(file,pos)?.find(x=>x.fileName===file)
    return {definition:d?range(d.textSpan):null}
  }
  const h=service.getSignatureHelpItems(file,pos,{}), s=h?.items[h.selectedItemIndex]
  return {signature:s?{label:display(s.prefixDisplayParts)+s.parameters.map(p=>display(p.displayParts)).join(display(s.separatorDisplayParts))+display(s.suffixDisplayParts),activeParameter:h.argumentIndex}:null}
}
require('readline').createInterface({input:process.stdin}).on('line',line=>{
  try{console.log(JSON.stringify({ok:true,...run(JSON.parse(line))}))}
  catch{console.log('{"ok":false}')}
})
