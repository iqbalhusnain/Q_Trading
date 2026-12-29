"use strict";
const $=s=>document.querySelector(s), pages=['Overview','Market Readiness','Strategy Signals','Open Positions','Trade History','Portfolio Analytics','Execution Quality','Accounting and Recovery','System Health','Settings and Audit'];
const icons=['M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z','M2 12h5l3-8 4 16 3-8h5','M4 19V9m5 10V3m5 16v-6m5 6V6','M3 7h18v13H3zM8 7V4h8v3M3 12h18','M3 11a9 9 0 1 1 2 7M3 5v6h6m3-5v7l4 2','M3 3v18h18M6 16l5-6 4 3 6-8','M2 15a10 10 0 0 1 20 0M12 15l5-6M4 19h16','M12 2l9 4v6q0 6-9 10-9-4-9-10V6zM8 12l3 3 5-6','M3 4h18v13H3zM12 17v4M7 21h10','M3 6h7m4 0h7M3 12h12m4 0h2M3 18h3m4 0h11M10 4h4v4h-4zM15 10h4v4h-4zM6 16h4v4H6z'];
let page=0,state,busy=false,range=0,seq=0;
const esc=x=>String(x??'\u2014').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const usd=x=>x==null?'\u2014':x.toLocaleString('en-US',{style:'currency',currency:'USD'}),pct=x=>(100*x).toFixed(2)+'%',color=x=>x>0?'good':x<0?'bad':'',btn=(cmd,title)=>'<button data-c="'+cmd+'">'+title+'</button>';
function card(label,value,detail='',cls=''){return '<div class="box"><span class="sub">'+label+'</span><div class="num '+cls+'">'+value+'</div><span class="sub">'+detail+'</span></div>'}
function kv(items){return Object.entries(items).map(([k,v])=>'<div class="kv">'+k+'<b>'+esc(v)+'</b></div>').join('')}
function box(title,body){return '<div class="box"><h2>'+title+'</h2>'+body+'</div>'}
function table(rows,fields){
 if(!rows?.length)return '<div class="empty">No records in this account</div>';
 let keys=fields?fields.split(' '):Object.keys(rows[0]);
 return '<div class="scroll"><table><thead><tr>'+keys.map(k=>'<th>'+esc(k.replaceAll('_',' ').replace('usd','USD'))+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+keys.map(k=>{
 let v=r[k],money=k.endsWith('_usd'),cls=money&&/pnl|return/.test(k)?color(v):v==='READY'?'good':k==='status'?'warn':'';
 return '<td class="'+cls+'" data-sort="'+esc(v)+'">'+esc(money?usd(v):typeof v==='number'?+v.toFixed(6):typeof v==='object'&&v?JSON.stringify(v):v)+'</td>'}).join('')+'</tr>').join('')+'</tbody></table></div>'
}
let plots=[];
function plot(data,key,short=false,format=usd){
 if(!data.length)return '<div class="empty">Awaiting verified observations</div>';
 let id=plots.push({data,key,short,format})-1;
 return '<div class="plot '+(short?'short':'')+'" id="p'+id+'"><svg></svg><label hidden></label></div>'
}
function draw(){
 plots.forEach(({data,key,short,format},i)=>{
 let el=$('#p'+i);if(!el)return;
 let w=el.clientWidth,h=short?100:240,x=j=>12+(w-120)*j/Math.max(data.length-1,1),a=data.map(r=>r[key]),mn=Math.min(...a),mx=Math.max(...a),y=v=>10+(mx-v)*(h-38)/(mx-mn||1);
 let path=a.map((v,j)=>(j?'L':'M')+x(j)+' '+y(v)).join(' '),c=short?'var(--bad)':'var(--mint)',svg=el.firstChild;
 svg.innerHTML='<defs><linearGradient id="g'+i+'" x2="0" y2="1"><stop stop-color="'+c+'" stop-opacity=".26"/><stop offset="1" stop-color="'+c+'" stop-opacity=".01"/></linearGradient></defs>'+
 Array.from({length:short?2:5},(_,j)=>{if(mn===mx&&j)return '';let v=mn+(mx-mn)*j/(short?1:4);return '<path stroke="var(--edge)" stroke-dasharray="4 4" d="M10 '+y(v)+'H'+(w-102)+'"/><text x="'+(w-4)+'" text-anchor="end" y="'+(y(v)+4)+'">'+format(v)+'</text>'}).join('')+
 '<path fill="url(#g'+i+')" d="'+path+' V'+(h-26)+'H12Z"/><path fill="none" stroke="'+c+'" stroke-width="2" d="'+path+'"/>'+
 data.map((r,j)=>j%Math.ceil(data.length/(w>600?6:2))?'':'<text x="'+x(j)+'" y="'+(h-4)+'">'+esc(r.trading_date||r.date)+'</text>').join('');
 svg.style='fill:var(--sub);font-size:11px';
 let l=el.lastChild;svg.onmousemove=e=>{let j=Math.min(a.length-1,Math.max(0,Math.round((e.clientX-svg.getBoundingClientRect().left-12)*(a.length-1)/(w-120))));l.hidden=false;l.style.left=Math.min(w-190,x(j))+'px';l.textContent=(data[j].trading_date||data[j].date)+'   '+format(a[j])};svg.onmouseleave=()=>l.hidden=true
 })
}
function analytics(days,trades){
 let values=trades.map(r=>r.total_return_usd),sum=x=>x.reduce((a,b)=>a+b,0),mean=x=>x.length?sum(x)/x.length:0,win=values.filter(x=>x>0),loss=values.filter(x=>x<0),streak=0,worst=0;
 [...trades].sort((a,b)=>a.closed_at_utc.localeCompare(b.closed_at_utc)).forEach(r=>{streak=r.total_return_usd<0?streak+1:0;worst=Math.max(streak,worst)});
 let returns=days.map(r=>r.return),sd=Math.sqrt(mean(returns.map(x=>(x-mean(returns))**2))),down=Math.sqrt(mean(returns.map(x=>Math.min(0,x)**2))),months={},symbols={},regimes={};
 for(let d of days){let m=d.trading_date.slice(0,7);months[m]=(months[m]??1)*(1+d.return)}
 for(let r of trades)regimes[r.regime]=(regimes[r.regime]||0)+r.total_return_usd;
 for(let r of trades)symbols[r.symbol]=(symbols[r.symbol]||0)+r.total_return_usd;
 return '<div class="split">'+box('Equity / USD',plot(days,'equity_usd')+plot(days,'drawdown_usd',true))+box('Sample &middot; '+days.length+' days / '+trades.length+' parents',(!trades.length?'Insufficient observations':kv({'Win rate':pct(win.length/trades.length),Expectancy:usd(mean(values)),'Profit factor':loss.length?(-sum(win)/sum(loss)).toFixed(2):null,'Average win':win.length?usd(mean(win)):null,'Average loss':loss.length?usd(mean(loss)):null,'Loss streak':worst,Reversal:usd(sum(trades.map(t=>t.realized_reversal_pnl_usd))),Momentum:usd(sum(trades.map(t=>t.momentum_pnl_usd))),'Worst day':pct(Math.min(...returns)),'Mean worst 5%':pct(mean([...returns].sort((a,b)=>a-b).slice(0,Math.ceil(.05*days.length)))),'Sharpe / 252':sd&&days.length>=60?(mean(returns)*Math.sqrt(252)/sd).toFixed(3):null,'Sortino / 252':down&&days.length>=60?(mean(returns)*Math.sqrt(252)/down).toFixed(3):null}))+ (trades.length<30?'<p class="warn">Small sample. Estimates are unstable.</p>':''))+'</div>'+box('Gross exposure',plot(days,'gross_exposure_usd'))+'<div class="split">'+box('Monthly returns',kv(Object.fromEntries(Object.entries(months).map(([k,v])=>[k,pct(v-1)]))))+box('Contribution by instrument',kv(Object.fromEntries(Object.entries(symbols).map(([k,v])=>[esc(k),usd(v)]))))+'</div>'+box('Contribution by entry regime &middot; trend / volatility',kv(Object.fromEntries(Object.entries(regimes).map(([k,v])=>[esc(k),usd(v)]))))
}
function render(){
 let s=state,a=s.account,d=a.daily||[],last=d.at(-1),eq=last?.equity_usd??100000,delta=eq-(d.at(-2)?.equity_usd??100000),tr=[...(a.completed||[])].sort((x,y)=>x.closed_at_utc.localeCompare(y.closed_at_utc)),per=a.control?.start_utc,mode=s.lab?'SYNTHETIC':a.control?.mode||'PAPER_INACTIVE',h='',stats={'MT5 feed':s.connection,'Technical readiness':s.ready+' / 28','Operational gate':s.operational?'Eligible':'Blocked','Clock sync':s.clock?'Confirmed':'Unverified','Last sync':s.last_sync,'Reconciliation':s.verified?.status,'Backup':s.backups[0]?.slice(6,22),'Observation start':per,'Observation days':per?d.length:0};
 plots=[];seq++;
 $('h1').textContent=$('#section').textContent=pages[page];$('#env').textContent=mode;$('#stamp').textContent='STRATEGY C   /   USD   /   '+(last?.trading_date||'PRE-OBSERVATION');
 $('#alert').innerHTML=s.error||s.controls.suspended||s.controls.paused||s.lab||!s.operational?'<div class="notice">'+esc(s.error||(s.controls.suspended?'Emergency suspension':s.controls.paused?'New entries paused':s.lab?'Synthetic exercise only. This account is isolated from prospective observation.':'Observation inactive or gated. Review market readiness, clock and integration checks.'))+'</div>':'';
 $('#actions').innerHTML=btn('verify','Reconcile')+btn('backup','Create backup');
 document.querySelectorAll('nav button').forEach((b,i)=>b.classList.toggle('on',i===page));
 if(!page){
 let view=range?d.slice(-range):d;
 h='<div class="grid">'+card(last?'Last marked equity':'Starting capital',usd(eq),'Cash &nbsp; '+usd(a.account?.cash_usd??100000))+card('Total return',pct(eq/100000-1),usd(eq-100000)+' &nbsp; since inception',color(eq-100000))+card('Daily P&L',last?usd(delta):'&mdash;','Previous session &nbsp; '+usd(eq-delta),color(delta))+card('Gross exposure',usd(last?.gross_exposure_usd||0),pct((last?.gross_exposure_usd||0)/eq)+' of equity')+'</div><div class="split">'+box('<div class="line between">Equity curve <select id="range"><option value="0">All sessions</option><option value="30">30 sessions</option><option value="7">7 sessions</option></select></div>',plot(view,'equity_usd')+'<div class="line between"><h2>Drawdown</h2><span class="bad">'+usd(last?.drawdown_usd)+'</span></div>'+plot(view,'drawdown_usd',true))+box('Operational status',kv(stats))+'</div><div class="split">'+box('Recent closed parents',table(tr.slice(-5),'symbol original_direction opened_at_utc closed_at_utc total_return_usd'))+box('Portfolio ledger',kv({'Starting capital':usd(100000),'Realized P&L':usd(a.account?.realized_pnl_usd),'Unrealized P&L':usd(last?.unrealized_pnl_usd),'Max drawdown':usd(last?.max_drawdown_usd),Capacity:usd(Math.max(0,eq-(last?.gross_exposure_usd||0))),'Open / pending':(a.positions?.length||0)+' / '+Object.keys(a.pending||{}).length}))+'</div>'
 }
 if(page===1)h=box('Market feed &middot; '+s.ready+' / 28 ready',btn('readiness','Check readiness')+table(s.market.map(r=>({...r,operational:s.operational?'Eligible':'Held',reason:r.status==='READY'?'':r.status})),'symbol status operational broker bid ask spread age_now last compatible warm decision_fx mark_fx revision session_check validated processed expired reason'));
 if(page===2)h=box('Daily signal monitor','<select id="instrument">'+s.market.map(r=>'<option>'+esc(r.symbol)+'</option>').join('')+'</select><div id="history"></div>'+table(s.market.map(r=>({...r,pending:a.pending?.[r.symbol],flip:(a.pending?.[r.symbol]||[]).some(x=>x.action==='flip'),reversal:r.signal?(r.signal>0?'Short':'Long'):null})),'symbol z er volatility er_class vol_class signal reversal flip pending status'))+box('Qualifying crossings',table((a.signals||[]).filter(x=>x.regime_ok).reverse(),'symbol signal_date sign z er_t vol_t disposition'));
 if(page===3)h=box('Open positions',table(a.positions,'symbol side state entry_timestamp avg_entry_price liquidation quantity notional_usd unrealized_usd bars remaining_holding_bars scheduled_exit_bar parent_trade_id'))+box('Scheduled actions',table(Object.entries(a.pending||{}).map(([symbol,actions])=>({symbol,actions}))));
 if(page===4)h=box('Completed parents','<div class="toolbar"><input placeholder="Search trades" id="search"><a href="/parents.csv" download>CSV</a><a href="/parents.xlsx" download>Excel</a></div>'+table(tr,'symbol parent_id original_direction opened_at_utc closed_at_utc original_allocated_usd realized_reversal_pnl_usd momentum_pnl_usd total_return_usd parent_return_pct regime'))+box('Individual fills',table(a.fills));
 if(page===5)h=analytics(d,tr);
 if(page===6)h=box('Execution timing',table(a.timing,'symbol action scheduled decision first_quote executed latency_seconds spread reference price difference slippage'))+box('Missed opportunities',table(a.missed))+box('Incidents',table(a.incidents))+box('Feed interruptions and incomplete polls',table(s.issues));
 if(page===7)h=box('Independent reconstruction',kv({'Last verification':s.last_check,'Verified equity':usd(s.verified?.ending_equity_usd),'Maximum error / USD':s.verified?.max_error_usd,'Recovery':s.controls.suspended?'Required':s.verified?.status}))+box('Backup inventory',btn('verify_backups','Verify inventory')+btn('restore','Restore newest to separate file')+table(s.backups.map(file=>({file,verification:s.inventory[file]||'Not checked this session'}))))+box('Incident history',table(a.incidents))+box('Accounting incidents and quarantines',table(a.quarantine));
 if(page===8)h=box('Local service',kv({...stats,'Build verification':s.tested?'Verified':'Held',Scheduler:s.task,'Next poll':s.next_poll,Heartbeat:s.heartbeat,Uptime:s.uptime+' s',Memory:s.ram+' MiB','Last session':last?.trading_date,'Last error':s.error||'None'}));
 if(page===9)h=box('Paper controls','<div class="toolbar">'+btn('pause','Pause entries')+btn('resume','Resume')+btn('suspend','Emergency suspension')+btn('shutdown','Shut down')+'</div>')+box('Prospective observation',kv(stats)+btn('activate','Review activation'))+box('Local audit',table(a.events));
 $('section').innerHTML=h;draw();
 if($('#range')){$('#range').value=range;$('#range').onchange=e=>{range=+e.target.value;render()}}
 if($('#search'))$('#search').oninput=e=>document.querySelectorAll('tbody tr').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(e.target.value.toLowerCase()));
 if($('#instrument')){let select=$('#instrument');select.onchange=async()=>{let v=++seq,rows=await fetch('/history/'+select.value).then(r=>r.json());if(seq!==v)return;$('#history').innerHTML=plot(rows,'price',false,n=>n.toFixed(5))+plot(rows,'z',true,n=>n.toFixed(2))+(rows.length?'Trend class'+plot(rows,'trend',true,String)+'Volatility class'+plot(rows,'vol',true,String):'');draw()};select.onchange()}
}
async function refresh(){let r=await fetch('/state');if(!r.ok)throw Error('Service unavailable');state=await r.json();render()}
function notify(x){let o=$('output');o.textContent=x;o.hidden=false;setTimeout(()=>o.hidden=true,5000)}
document.onclick=async e=>{
 let th=e.target.closest('th');
 if(th){let body=th.closest('table').tBodies[0],k=th.cellIndex,dir=th.dir==='rtl'?-1:1;th.dir=dir===1?'rtl':'ltr';let val=r=>r.cells[k].dataset.sort;[...body.rows].sort((a,b)=>dir*((+val(a)- +val(b))||val(a).localeCompare(val(b)))).forEach(r=>body.append(r));return}
 let command=e.target.dataset.c;if(!command||busy)return;
 let phrase='';
 if(command==='activate'||command==='restore'){phrase=prompt(command==='activate'?'Type START SIMULATED OBSERVATION to request activation':'Type RESTORE COPY to restore to a new file');if(!phrase)return}
 if(['shutdown','suspend','resume'].includes(command)&&!confirm('Confirm '+command+'?'))return;
 busy=true;
 try{let r=await fetch('/command',{method:'POST',headers:{'X-Paper':state.token},body:JSON.stringify({command,phrase})});notify((await r.json()).message);if(command!=='shutdown')await refresh()}catch{notify('Service offline')}finally{busy=false}
};
$('nav').innerHTML=pages.map((p,i)=>'<button><svg viewBox="0 0 24 24"><path d="'+icons[i]+'"/></svg>'+p+'</button>').join('');
document.querySelectorAll('nav button').forEach((b,i)=>b.onclick=()=>{page=i;document.body.classList.remove('show');render()});
$('#menu').onclick=()=>document.body.classList.toggle('show');
function theme(light){document.body.classList.toggle('light',light);$('#theme').textContent=light?'Dark mode':'Light mode';localStorage.light=+light}
theme(localStorage.light==='1');$('#theme').onclick=()=>theme(localStorage.light!=='1');
window.onresize=draw;refresh().catch(e=>notify(e.message));setInterval(()=>{if(!busy&&![2,4].includes(page))refresh().catch(()=>notify('Service offline'))},15000);
