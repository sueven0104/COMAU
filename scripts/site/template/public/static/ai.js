window.quoteAI=(()=>{
  const leave=()=>{document.body.replaceChildren();location.replace('/');};
  const channel=typeof BroadcastChannel==='undefined'?null:new BroadcastChannel('qi-access');
  if(channel)channel.onmessage=e=>{if(e.data==='logout')leave()};
  document.querySelector('#signOut').onclick=async()=>{
    if(!confirm('确认退出路演系统？未保存的试算将被清空。'))return;
    try{
      const r=await fetch('/api/logout',{method:'POST',headers:{'X-QuoteIntel':'roadshow','Content-Type':'application/json'},body:'{}'});
      if(!r.ok)throw Error();
      channel?.postMessage('logout');leave();
    }catch{alert('未能退出，请稍后重试。')}
  };
  window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
  async function verify(){
    try{const r=await fetch('/api/ai/status',{cache:'no-store'});if(r.status===401)leave()}catch{}
  }
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)verify()});
  setInterval(()=>{if(!document.hidden)verify()},60000);
  let allowed=false;
  const ready=fetch('/api/ai/status',{cache:'no-store'}).then(async response=>{
    if(response.status===401)leave();
    if(!response.ok)throw Error();
    const status=await response.json();
    allowed=!!status.allowed;
    return allowed;
  }).catch(()=>false).then(canUse=>{
    const label=document.querySelector('#modelLabel');
    if(label)label.textContent=canUse?'AI 智能解析':'路演查询';
    const rfq=document.querySelector('#liveRFQ');
    rfq.checked=canUse;
    for(const id of ['liveRFQ','allowCategory']){
      const field=document.getElementById(id);
      field.disabled=!canUse||(id==='allowCategory'&&document.querySelector('#maskToggle').checked);
      field.parentNode.hidden=!canUse;
    }
    document.querySelector('#sampleMode').hidden=canUse;
    return canUse;
  });
  return {ready,enabled:()=>allowed};
})();
