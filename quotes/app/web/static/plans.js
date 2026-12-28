export function plans(root,api,toast,open) {
  const money=n=>(n/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  let items=[],project='',selected='',baseline='',version=0;
  const find=s=>root.querySelector(s);
  const picker=find('select'),body=find('tbody');
  const differences=document.createElement('div');
  differences.className='plan-table plan-diff';
  root.append(differences);
  let comparison=0,refreshVersion=0;
  function draw(){
    comparison++;
    differences.replaceChildren();
    const rows=items.filter(r=>r.project===project);
    const ref=rows.find(r=>r.id===baseline)||rows.at(-1);
    baseline=ref?.id;
    find('summary span').textContent=items.length?'共 '+items.length+' 个方案'+(selected?' · 当前载入 '+selected:''):'暂无方案';
    find('.plan-table').hidden=!rows.length;
    find('p').textContent=rows.length?'点选基准查看主报价差额。金额均为人民币未税。载入会替换当前试算，请先保存需要保留的调整。':'匹配主机厂空表后，在 Cost Summary 中保存方案。下次可直接从这里载入。';
    body.replaceChildren();
    for(const row of rows){
      const tr=body.insertRow();
      const diff=row.price-ref.price;
      const radio=document.createElement('input');
      radio.type='radio';radio.name='quote-base';radio.checked=row===ref;
      radio.setAttribute('aria-label',row.name+' 设为基准');
      radio.onchange=()=>{
        const focused=document.activeElement===radio;
        baseline=row.id;draw();
        if(focused)body.querySelector('input:checked')?.focus({preventScroll:true});
      };
      tr.insertCell().append(radio);
      const title=tr.insertCell();
      title.textContent=row.name;
      const time=document.createElement('small');time.textContent=row.created;title.append(time);
      for(const value of [money(row.cost),row.margin/100+'%',money(row.price),row===ref?'基准':(diff>0?'+':'')+money(diff),...row.fca.map(money)])
        tr.insertCell().textContent=value;
      const actions=tr.insertCell();
      for(const label of row===ref?['载入','删除']:['载入','参数差异','删除']){
        const btn=document.createElement('button');btn.className='btn btn-ghost sm';btn.textContent=label;
        btn.onclick=async()=>{
          if(label==='删除'&&!confirm('确认删除「'+row.name+'」？此操作无法撤销。'))return;
          btn.disabled=true;
          try{
            const url='/api/demo/plans/'+row.id;
            if(label==='参数差异'){
              const seq=++comparison;
              const values=await api(url+'/compare/'+ref.id,{cache:'no-store'});
              if(seq!==comparison)return;
              differences.replaceChildren();
              if(!values.length){differences.textContent='两版输入参数相同';return}
              const table=document.createElement('table');
              for(const cells of [['参数差异 · '+values.length+' 项',ref.name+'（基准）',row.name],...values]){
                const line=table.insertRow();
                for(const text of cells)line.insertCell().textContent=text;
              }
              differences.append(table);
            }else if(label==='删除'){
              await api(url,{method:'DELETE'});
              await refresh();
            }else{
              const v=++version;
              const data=await api(url+'/open',{method:'POST'});
              if(v!==version)return;
              open(data);
              selected=row.project+' · '+row.name;root.open=false;draw();
            }
          }catch(e){toast(e.message,'error')}finally{btn.disabled=false}
        };
        actions.append(btn);
      }
    }
  }
  async function refresh(preferred){
    const v=++version;
    refreshVersion=v;
    root.setAttribute('aria-busy','true');
    try{
      const data=await api('/api/demo/plans',{cache:'no-store'});
      if(v!==version)return;
      items=data;
      const projects=[...new Set(items.map(x=>x.project))].sort();
      project=[preferred,project,...projects].find(k=>projects.includes(k))||'';
      picker.replaceChildren(...projects.map(k=>new Option(k,k)));
      picker.hidden=!projects.length;picker.value=project;
      draw();
    }catch(e){if(v===version){body.replaceChildren();find('p').textContent=e.message;}}
    finally{if(refreshVersion===v)root.removeAttribute('aria-busy');}
  }
  picker.onchange=()=>{project=picker.value;draw()};
  return {
    mask(on){
      version++;items=[];selected='';draw();root.hidden=on;
      if(!on)refresh();
    },
    reset(){version++;selected='';draw()},
    bind(container,batch,cost,plan,active){
      const box=container.querySelector('.plan-save');
      const button=box.querySelector('button'),input=box.querySelector('input');
      box.querySelector('span').textContent=plan?'已载入「'+plan.name+'」 · 修改后可另存':'保存当前匹配结果、参数和报价';
      input.placeholder=plan?'新方案名称':'方案名称，如 基准报价';
      button.onclick=async()=>{
        const name=input.value.trim(),settings=cost.settings();
        if(!name){input.focus();toast('请填写方案名称','error');return}
        if(!settings){toast('请先核对试算参数','error');return}
        button.disabled=input.disabled=true;button.textContent='核对并保存中…';
        try{
          const saved=await api('/api/inquiry/'+batch+'/plans',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,settings})});
          if(!active())return;
          input.value='';
          box.querySelector('span').textContent='已保存「'+saved.name+'」 · 继续修改可另存';
          await refresh(saved.project);
          if(active()){root.open=true;toast('已保存，点击方案库可对比或载入')}
        }catch(e){toast(e.message,'error')}
        finally{input.disabled=button.disabled=false;button.textContent='保存为新方案'}
      };
      box.querySelector('a').onclick=e=>{
        e.preventDefault();root.open=true;refresh(cost.project);root.scrollIntoView({block:'start'});
      };
    }
  }
}
