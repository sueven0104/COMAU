// Only the numeric formulas generated for sealed demo workbooks. No eval, macros or external references.
// A new unsupported formula stops the estimate instead of silently reusing a cached price.
const operators = {
  '+': [2,(a,b)=>a+b], '-':[2,(a,b)=>a-b], '*':[3,(a,b)=>a*b], '/':[3,(a,b)=>a/b],
  '>':[1,(a,b)=>a>b], '<':[1,(a,b)=>a<b], '=':[1,(a,b)=>a===b],
  '>=':[1,(a,b)=>a>=b], '<=':[1,(a,b)=>a<=b], '<>':[1,(a,b)=>a!==b]
};
function rounded(v,n,up=false) {
  const factor = 10**n, x = Math.abs(v)*factor;
  const nearest = Math.round(x);
  const y = Math.abs(x-nearest) < Number.EPSILON*x*2 ? nearest : x;
  return Math.sign(v)*(up ? Math.ceil(y) : Math.floor(y+0.5+Number.EPSILON*y))/factor;
}
const functions = {
  SUM: a => a.reduce((x,y)=>x+y,0), MAX:a=>Math.max(...a), MIN:a=>Math.min(...a),
  AVERAGE:a=>functions.SUM(a)/a.length, COUNT:a=>a.length, ABS:([a])=>Math.abs(a),
  ROUND:([v,n])=>rounded(v,n), ROUNDUP:([v,n])=>rounded(v,n,true)
};
const token = /\s*(?:((?:'[^']+'|[A-Za-z][A-Za-z0-9_]*)!)?([A-Z]{1,3})(\d+)(?::([A-Z]{1,3})(\d+))?|(\d+(?:\.\d+)?)|([A-Z]+|""|>=|<=|<>|[(),+*/<>=-]))/y;
const colNo = c => [...c].reduce((n,k)=>n*26+k.charCodeAt(0)-64,0);
function col(n){return (n>26?col(Math.floor((n-1)/26)):'')+String.fromCharCode(65+(n-1)%26);}
function compile(key,formula) {
  const text = formula.slice(1).replaceAll('$',''), scope = key.slice(0,key.lastIndexOf('!')+1);
  let pos=0, next;
  const fail=()=>{throw Error('暂不支持的成本公式 '+key+' '+formula);};
  function advance(){
    if(pos===text.length){next=null;return;}
    token.lastIndex=pos;
    const m=token.exec(text);
    if(!m)fail();
    pos=token.lastIndex;
    next=m;
  }
  const take=x=>{if(next?.[7]!==x)fail();advance();};
  function expr(min=1){
    const m=next;
    if(!m)fail();
    advance();
    const op=m[7];
    let left;
    if(m[2]){
      const prefix=m[1]?.replaceAll("'","")||scope;
      const id=prefix+m[2]+m[3];
      if(!m[4])left=get=>get(id);
      else{
        const refs=[];
        for(let i=+m[3];i<=+m[5];i++)for(let j=colNo(m[2]);j<=colNo(m[4]);j++)refs.push(prefix+col(j)+i);
        left=get=>refs.map(get);
      }
    }else if(m[6])left=()=>Number(m[6]);
    else if(op==='""')left=()=>'';
    else if(op==='('){left=expr();take(')');}
    else if(op==='-'){const value=expr(4);left=get=>-value(get);}
    else {
      take('(');
      const args=[expr()];
      while(next?.[7]===','){advance();args.push(expr());}
      take(')');
      if(op==='IF')left=get=>args[0](get)?args[1](get):args[2](get);
      else if(op==='AND')left=get=>args.every(f=>f(get));
      else if(op==='OR')left=get=>args.some(f=>f(get));
      else if(Object.hasOwn(functions,op))left=get=>functions[op](args.flatMap(f=>f(get)).filter(Number.isFinite));
      else fail();
    }
    while(next && operators[next[7]]?.[0]>=min){
      const [prec,fn]=operators[next[7]], a=left;
      advance();
      const b=expr(prec+1);
      left=get=>fn(a(get),b(get));
    }
    return left;
  }
  advance();
  const fn=expr();
  if(next)fail();
  return fn;
}

export function workbookCalculator({values,formulas}) {
  const steps=new Map(Object.entries(formulas).map(([key,f])=>[key,compile(key,f)]));
  return inputs=>{
    const cache={...inputs};
    const pending=new Set();
    function read(key){
      if(Object.hasOwn(cache,key))return cache[key];
      if(!steps.has(key))return values[key];
      if(pending.has(key))throw Error('循环引用 '+key);
      pending.add(key);
      const value=steps.get(key)(read);
      pending.delete(key);
      cache[key]=value;
      return value;
    }
    return read;
  };
}
