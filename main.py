import io
import re
from urllib.parse import urljoin
from html import unescape
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import requests
import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import json
import streamlit.components.v1 as components
import yfinance as yf

FUNDS = dict(SPY='S&P500', XLK='情報技術', XLC='通信サービス', XLY='一般消費財', XLP='生活必需品', XLV='ヘルスケア', XLU='公益事業', XLF='金融', XLI='資本財', XLB='素材', XLE='エネルギー', XLRE='不動産')
BASE='https://www.ssga.com/us/en/intermediary/etfs/library-content/products/fund-data/etfs/us/navhistory-daily-us-{}.xlsx'
st.set_page_config(page_title='ETF資金動向 v1.3.0',layout='wide')
st.title('ETF資金流入・流出 v1.3.0')
st.caption('発行済口数とNAVによる純設定・解約額の推計。売買代金とは別物です。')

def parse(data):
    book=pd.ExcelFile(io.BytesIO(data))
    for sheet in book.sheet_names:
        raw=pd.read_excel(book,sheet_name=sheet,header=None)
        for i in range(min(35,len(raw))):
            names=[str(x).lower().strip() for x in raw.iloc[i]]
            d=next((j for j,x in enumerate(names) if 'date' in x),None)
            n=next((j for j,x in enumerate(names) if ('nav' in x or 'net asset value' in x) and not any(k in x for k in ['return','change','premium','date','total','net assets'])),None)
            s=next((j for j,x in enumerate(names) if 'shares outstanding' in x or 'outstanding shares' in x),None)
            if None in (d,n,s): continue
            a=raw.iloc[i+1:,[d,n,s]].copy(); a.columns=['date','nav','shares']
            a['date']=pd.to_datetime(a.date,errors='coerce')
            for c in ['nav','shares']: a[c]=pd.to_numeric(a[c].astype(str).str.replace(',','',regex=False).str.replace('$','',regex=False),errors='coerce')
            if 'million' in names[s] or '(mn)' in names[s] or '(m)' in names[s]: a['shares']*=1e6
            a=a.dropna(subset=['date']).sort_values('date').drop_duplicates('date',keep=False).set_index('date')
            if len(a)>1: return a
    raise ValueError('日付・NAV・発行済口数の列が見つかりません')

@st.cache_data(ttl=3600,show_spinner=False)
def fetch(t):
    root='https://www.ssga.com'
    slug={'SPY':'spdr-sp-500-etf-trust','XLK':'technology-select-sector-spdr-fund','XLC':'communication-services-select-sector-spdr-fund','XLY':'consumer-discretionary-select-sector-spdr-fund','XLP':'consumer-staples-select-sector-spdr-fund','XLV':'health-care-select-sector-spdr-fund','XLU':'utilities-select-sector-spdr-fund','XLF':'financial-select-sector-spdr-fund','XLI':'industrial-select-sector-spdr-fund','XLB':'materials-select-sector-spdr-fund','XLE':'energy-select-sector-spdr-fund','XLRE':'real-estate-select-sector-spdr-fund'}[t]
    headers={'User-Agent':'Mozilla/5.0'}
    errors=[]; urls=[]
    direct=root+'/library-content/products/fund-data/etfs/us/navhist-us-en-'+t.lower()+'.xlsx'
    try:
        r=requests.get(direct,headers=headers,timeout=15); r.raise_for_status()
        return parse(r.content),'取得元: '+direct
    except Exception as e: errors.append(f'{direct}: {e}')
    for prefix in ['/us/en/intermediary/etfs/','/us/en/intermediary/']:
        page=root+prefix+slug+'-'+t.lower()
        try:
            r=requests.get(page,headers=headers,timeout=10); r.raise_for_status()
            for link in re.findall(r'["\']([^"\']+\.xlsx(?:\?[^"\']*)?)["\']',r.text,re.I):
                if 'nav' in link.lower() and t.lower() in link.lower():
                    u=urljoin(r.url,unescape(link));
                    if u.startswith('https://www.ssga.com/'): urls.append(u)
        except Exception as e: errors.append(f'公式商品ページ: {e}')
    for prefix in ['/','/us/en/intermediary/etfs/','/us/en/intermediary/']:
        for stem in ['navhistory-daily-us-','navhist-us-','navhistory-us-']:
            urls.append(root+prefix+'library-content/products/fund-data/etfs/us/'+stem+t.lower()+'.xlsx')
    for url in dict.fromkeys(urls):
        try:
            r=requests.get(url,headers=headers,timeout=8); r.raise_for_status()
            return parse(r.content),'取得元: '+url
        except Exception as e: errors.append(f'{url}: {e}')
    return None,'\n'.join(errors)

@st.cache_data(ttl=3600,show_spinner=False)
def history(t):
    try:
        a=yf.Ticker(t).history(period='2y',auto_adjust=False,actions=True)
        a.index=pd.to_datetime(a.index).tz_localize(None).normalize()
        return a
    except Exception: return pd.DataFrame()

def calculate(a, calendar):
    a=a.copy().reindex(calendar); a.index.name='date'
    a[['nav','shares']]=a[['nav','shares']].where(a[['nav','shares']]>0)
    ratio=a.shares/a.shares.shift(); nr=a.nav/a.nav.shift()
    # Large changes or reciprocal NAV/share moves may be split or bad data.
    suspect=(ratio>1.4)|(ratio<0.7)|(nr>1.4)|(nr<0.7)
    a['flow']=(a.shares-a.shares.shift())*a.nav.shift()
    a.loc[suspect,'flow']=np.nan
    a['aum']=a.nav*a.shares
    return a

if st.button('最新データを再取得'):
    st.cache_data.clear(); st.rerun()
manual=st.file_uploader('自動取得できない場合：公式NAV履歴Excelを追加（ファイル名にETF記号）',type=['xlsx'],accept_multiple_files=True)
with st.spinner('公式データと株価を取得中…'):
    with ThreadPoolExecutor(max_workers=6) as pool: results=dict(zip(FUNDS,pool.map(fetch,FUNDS)))
    spy=history('SPY'); fxh=history('JPY=X')
for f in manual:
    import re
    t=next((t for t in FUNDS if re.search(r'(?<![A-Z])'+t+r'(?![A-Z])',f.name.upper())),None)
    if t:
        try: results[t]=(parse(f.getvalue()),'')
        except Exception as e: st.warning(f'{t}: {e}')
    else: st.warning(f'{f.name}: ETF記号を認識できません')
fx=float(fxh.Close.dropna().iloc[-1]) if not fxh.empty and not fxh.Close.dropna().empty else 150.0
fx=st.number_input('円換算レート（全期間に同じレートを適用）',min_value=1.,value=fx,step=0.1)
st.caption('為替取得日: '+(str(fxh.Close.dropna().index[-1].date()) if not fxh.empty and not fxh.Close.dropna().empty else '取得不可・150円を仮設定。変更してください'))
valid={t:a for t,(a,e) in results.items() if a is not None}
if spy.empty: st.error('SPY営業日データ取得不可。欠損を確認できないため純流入ランキングを停止します。'); st.stop()
# Exclude current US calendar day conservatively, even after close.
cut=pd.Timestamp.now(tz='America/New_York').tz_localize(None).normalize()
calendar=spy.index[spy.index<cut].unique().sort_values()
flows={t:calculate(a,calendar) for t,a in valid.items()}
for t,(a,e) in results.items():
    if a is None: st.warning(f'{t} 公式履歴取得不可')
with st.expander('公式データ取得診断（URL・エラー詳細）'):
    for t,(a,e) in results.items(): st.text(t+' '+(e or '手動ファイル取得成功'))
common=calendar
for k in FUNDS:
    if k in flows: common=common.intersection(flows[k].index[flows[k].flow.notna()])
latest=common[-1] if len(common) else calendar[-1]
st.caption(f'株価最新確定日: {calendar[-1].date()} / 取得済みETF共通有効日: {latest.date()}（取得失敗ETFは除く）')
end=st.date_input('分析基準日（米国取引日）',value=latest.date(),min_value=calendar[0].date(),max_value=calendar[-1].date())
cal=calendar[calendar<=pd.Timestamp(end)]
if not len(cal): st.stop()
end=cal[-1]; st.write(f'比較基準日：{end.date()}（全ETF共通）')
window=st.selectbox('集計期間（営業日）',[1,5,10,20,60],index=3)
def summary(t):
    a=flows.get(t); x=a.loc[:end].tail(window) if a is not None else pd.DataFrame()
    good=len(x)==window and x.flow.notna().all()
    f=x.flow.sum() if good else np.nan
    prev=a.aum.shift().reindex(x.index).iloc[0] if good else np.nan
    return {'ETF':t,'業種':FUNDS[t],'純流入 億ドル':f/1e8,'純流入 億円':f*fx/1e8,'純流入率 %':f/prev*100 if pd.notna(prev) and prev>0 else np.nan,'有効日数':int(x.flow.notna().sum()) if len(x) else 0}
with st.spinner('全ETFの売買代金を計算中…'):
    with ThreadPoolExecutor(max_workers=6) as pool: prices=dict(zip(FUNDS,pool.map(history,FUNDS)))
def turnover_summary(t):
    p=prices[t]
    if p.empty: return {'概算売買代金 億円':np.nan,'上昇日 億円':np.nan,'下降日 億円':np.nan,'横ばい日 億円':np.nan,'売買有効日数':0}
    p=p.reindex(calendar); amount=(p.Close*p.Volume).where((p.Close>0)&(p.Volume>=0)); direction=p.Close.diff(); x=pd.DataFrame({'amount':amount,'direction':direction}).loc[:end].tail(window).dropna()
    out={'売買有効日数':len(x)}
    for name,mask in [('概算売買代金',x.amount.notna()),('上昇日',x.direction>0),('下降日',x.direction<0),('横ばい日',x.direction==0)]:
        out[name+' 億円']=x.loc[mask,'amount'].sum()*fx/1e8 if len(x)==window else np.nan
        out[name+' 億ドル']=x.loc[mask,'amount'].sum()/1e8 if len(x)==window else np.nan
    return out
trade=pd.DataFrame([{'ETF':t,'業種':FUNDS[t],**turnover_summary(t)} for t in FUNDS])
st.subheader('金額ベースの売買活動（純資金流入とは別）')
st.dataframe(trade.round(2),hide_index=True,use_container_width=True)
st.caption('終値×出来高の概算。上昇・下降は前日終値比。売買代金は買い資金・売り資金そのものではありません。')
table=pd.DataFrame([summary(t) for t in FUNDS]); rank=table[table.ETF!='SPY'].sort_values('純流入 億円',ascending=False)
st.subheader('11セクター資金ランキング')
st.dataframe(pd.concat([rank,table[table.ETF=='SPY']]).round(2),hide_index=True,use_container_width=True)
st.caption('欠損値は取得不可。SPYは比較対象であり、11セクターに合算しません。')
chart=rank.dropna(subset=['純流入 億円']).copy()
if len(chart):
    chart['方向']=np.where(chart['純流入 億円']>=0,'純流入','純流出')
    fig=px.bar(chart,x='純流入 億円',y='ETF',orientation='h',color='方向',color_discrete_map={'純流入':'#d62728','純流出':'#16834b'},template='plotly_white'); fig.update_yaxes(autorange='reversed'); st.plotly_chart(fig,use_container_width=True)
t=st.selectbox('詳しく見るETF',list(FUNDS),index=1,format_func=lambda t:f'{t} {FUNDS[t]}')
r=summary(t); st.subheader(f'{t} の資金動向')
if pd.notna(r['純流入 億円']):
    f=r['純流入 億円']; st.metric(f'{window}営業日の純流入・流出（推計）',f'{f:+,.2f} 億円'); st.write(f'{abs(f):,.2f}億円相当の'+('純設定（流入）' if f>0 else '純解約（流出）' if f<0 else '純増減なし')+'。株価上昇や機関投資家の購入を保証するものではありません。')
else: st.warning('必要な営業日のデータが揃っていません。純流入額は表示しません。')
st.subheader('10月〜11月の資金動向・株価比較')
default_start=max(calendar[0].date(), min(pd.Timestamp('2026-10-01').date(),end.date()))
start=st.date_input('グラフ開始日',value=default_start,min_value=calendar[0].date(),max_value=end.date())
idx=calendar[(calendar>=pd.Timestamp(start))&(calendar<=end)]
if not len(idx): st.error('期間内に営業日がありません'); st.stop()
unit=st.radio('金額単位',['億円','億ドル'],horizontal=True)
scale=fx/1e8 if unit=='億円' else 1/1e8

def series(t):
    a=flows.get(t,pd.DataFrame(index=calendar,columns=['flow','aum'],dtype=float)).copy()
    a['日別']=a.flow*scale
    for n in [1,5,10,20,60]: a[f'{n}日']=a['日別'].rolling(n,min_periods=n).sum()
    a['加速']=a['5日']-a['5日'].shift(5)
    a['流入']=a['日別'].clip(lower=0)
    a['流出']=(-a['日別']).clip(lower=0)
    for n in [5,10,20,60]:
        for c in ['流入','流出']:
            a[f'{c}{n}日']=a[c].rolling(n,min_periods=n).sum()
    for c in ['流入','流出']:
        a[c+'加速']=a[c+'5日']-a[c+'5日'].shift(5)
    p=prices[t].reindex(calendar)
    a['株価']=p['Close'] if 'Close' in p else np.nan
    a['RS']=a['株価']/spy.Close.reindex(calendar)
    return a
allseries={k:series(k) for k in FUNDS}
a=allseries[t]; x=a.reindex(idx).copy(); x['累積']=x['日別'].cumsum(skipna=False)
for c in ['流入','流出']:
    x['累積'+c]=x[c].cumsum(skipna=False)
for c in ['株価','RS']:
    first=x[c].iloc[0]
    x[c+'指数']=x[c]/first*100 if pd.notna(first) and first>0 else np.nan

def fmt(v): return f'{v:+,.2f} {unit}' if pd.notna(v) else '取得不可'
cols=st.columns(2)
cols[0].metric('期間内の純流入・流出',fmt(x['累積'].iloc[-1]))
cols[1].metric('直近5日とその前5日の差',fmt(a.loc[end,'加速']))
st.caption('加速＝直近5営業日の純流入額 − その前の5営業日の純流入額。プラスは改善、マイナスは悪化。流出の縮小も改善に含みます。')
last=a.loc[:end,'日別']; sign=np.sign(last.iloc[-1]); streak=0
if pd.notna(sign) and sign!=0:
    for v in reversed(last.tolist()):
        if pd.isna(v) or np.sign(v)!=sign: break
        streak+=1
st.write(f'連続純流入・流出：{streak}営業日（'+('流入' if sign>0 else '流出' if sign<0 else 'なし／不明')+'）')
if streak: st.write('現在の連続期間の開始日：'+str(last.index[-streak].date()))
if x['日別'].isna().any(): st.warning('期間内に欠損があります。累積は最初の欠損以降を表示しません。')
fig=make_subplots(rows=4,cols=1,shared_xaxes=True,vertical_spacing=.07,subplot_titles=('① 日別純資金流入・流出','② 期間開始からの累積純資金流入','③ 5日・20日純流入と加速','④ 株価・対SPY相対強度（開始日100）'))
fig.add_trace(go.Bar(x=x.index,y=x['日別'],name='日別',marker_color=np.where(x['日別']>=0,'#dc2626','#16834b')),row=1,col=1)
fig.add_trace(go.Scatter(x=x.index,y=x['累積'],name='累積',line=dict(color='#2563eb'),connectgaps=False),row=2,col=1)
for c,color in [('5日','#dc2626'),('20日','#2563eb'),('加速','#9333ea')]: fig.add_trace(go.Scatter(x=x.index,y=x[c],name=c,line=dict(color=color),connectgaps=False),row=3,col=1)
for c,color in [('株価指数','#111827'),('RS指数','#d97706')]: fig.add_trace(go.Scatter(x=x.index,y=x[c],name=c,line=dict(color=color),connectgaps=False),row=4,col=1)
for r in [1,2,3]: fig.update_yaxes(title_text=unit,row=r,col=1,zeroline=True)
fig.update_layout(template='plotly_white',height=1050,hovermode='x unified',margin=dict(l=15,r=15,t=65,b=35),legend=dict(orientation='h',y=-.07),font=dict(color='black'))
fig.update_xaxes(tickformat='%m/%d',showticklabels=True)
st.plotly_chart(fig,use_container_width=True)
st.caption('4段の横軸は同じ日付。赤は純流入、緑は純流出。株価は未調整終値、RSは株価÷SPY終値。先行・遅行は目視確認用で、因果関係を示しません。')

st.subheader('流入と流出を分けて確認')
st.caption('日別純設定・解約推計の正負を別々に集計。流出は正の絶対額で表示。同一日の総設定額・総解約額は取得していません。')
def split_stats(z):
    good=len(z)>0 and z['日別'].notna().all()
    i=z['流入'].sum() if good else np.nan
    o=z['流出'].sum() if good else np.nan
    return {'流入合計':i,'流出合計':o,'差引':i-o,'流入/流出':i/o if good and o>0 else np.nan,'流入日数':int((z['日別']>0).sum()),'流出日数':int((z['日別']<0).sum()),'横ばい日数':int((z['日別']==0).sum()),'有効日数':int(z['日別'].notna().sum()),'対象日数':len(z)}
s=split_stats(x)
c1,c2,c3=st.columns(3)
c1.metric('流入合計',fmt(s['流入合計']))
c2.metric('流出合計（絶対額）',fmt(s['流出合計']))
c3.metric('差引純流入',fmt(s['差引']))
st.write(f"流入日数 {s['流入日数']} / 流出日数 {s['流出日数']} / 有効日数 {s['有効日数']} / 対象 {s['対象日数']}（営業日）")
fig2=make_subplots(rows=4,cols=1,shared_xaxes=True,vertical_spacing=.07,subplot_titles=('累積流入・累積流出・差引','直近5日間の流入と流出','流入・流出の加速（前5日との差）','株価とRS（開始日100）'))
for row, items in [(1,[('累積流入','#dc2626'),('累積流出','#16834b'),('累積','#2563eb')]),(2,[('流入5日','#dc2626'),('流出5日','#16834b')]),(3,[('流入加速','#dc2626'),('流出加速','#16834b')]),(4,[('株価指数','#111827'),('RS指数','#d97706')])]:
    for c,color in items: fig2.add_scatter(x=x.index,y=x[c],name=c,line=dict(color=color),connectgaps=False,row=row,col=1)
    fig2.update_yaxes(title_text=unit if row<4 else '指数',row=row,col=1,zeroline=True)
fig2.update_layout(template='plotly_white',height=1000,hovermode='x unified',margin=dict(l=20,r=20,t=70,b=90),legend=dict(orientation='h',y=-.08))
fig2.update_xaxes(tickformat='%m/%d',showticklabels=True)
st.plotly_chart(fig2,use_container_width=True)
st.caption('流出加速がプラスなら流出増加、マイナスなら流出減少。累積流出線は絶対額なので減少しません。')
rows=[]
for k,v in allseries.items():
    for n in [5,10,20,60]:
        z=v.loc[:end].tail(n)
        d=split_stats(z)
        if len(z)!=n:
            for c in ['流入合計','流出合計','差引','流入/流出']: d[c]=np.nan
        rows.append({'ETF':k,'期間':n,**d,'流入加速':v.loc[end,'流入加速'],'流出加速':v.loc[end,'流出加速']})
split_table=pd.DataFrame(rows)
st.subheader('全ETFの流入・流出比較')
n=st.selectbox('分離集計期間',[5,10,20,60],index=2)
view=split_table[split_table['期間']==n].copy()
st.dataframe(view.round(2),hide_index=True,use_container_width=True)
f=go.Figure()
for c,color in [('流入合計','#dc2626'),('流出合計','#16834b')]: f.add_bar(x=view.ETF,y=view[c],name=c,marker_color=color)
f.update_layout(template='plotly_white',barmode='group',yaxis_title=unit,height=430)
st.plotly_chart(f,use_container_width=True)
period_rows=[]
for k,v in allseries.items():
    z=v.reindex(idx)
    for freq,label in [('W-FRI','週'),('M','月')]:
        for key,g in z.groupby(z.index.to_period(freq)):
            d=split_stats(g)
            period_rows.append({'ETF':k,'区分':label,'開始':str(g.index[0].date()),'終了':str(g.index[-1].date()),**d,'日平均流入':d['流入合計']/len(g),'日平均流出':d['流出合計']/len(g)})
period_table=pd.DataFrame(period_rows)
st.subheader('週別・月別の流入と流出')
st.dataframe(period_table[period_table.ETF==t].round(2),hide_index=True,use_container_width=True)
st.caption('選択期間で切り取った週・月。欠損がある期間の金額は表示しません。比率は流出ゼロの場合も表示しません。')
st.download_button('流入・流出分離CSV',split_table.to_csv(index=False).encode('utf-8-sig'),'split_flow.csv')

st.subheader('11セクターの累積資金動向')
fig=go.Figure()
for k in FUNDS:
    if k=='SPY': continue
    y=allseries[k].reindex(idx)['日別'].cumsum(skipna=False)
    fig.add_scatter(x=idx,y=y,name=k+' '+FUNDS[k],connectgaps=False)
fig.update_layout(template='plotly_white',height=480,yaxis_title=unit,hovermode='x unified',legend=dict(orientation='h',y=-.2))
st.plotly_chart(fig,use_container_width=True)
st.subheader('短期・中期の資金流入比較')
multi=pd.DataFrame([{'ETF':k,'業種':FUNDS[k],**{f'{n}日':v.loc[end,f'{n}日'] for n in [1,5,10,20,60]},'加速':v.loc[end,'加速'],'公式最新日':str(valid[k].index.max().date()) if k in valid else '取得不可'} for k,v in allseries.items()])
st.dataframe(multi.round(2),hide_index=True,use_container_width=True)
st.caption('単位：'+unit+'。各期間の全営業日が揃った場合のみ集計。')
st.subheader('月別純資金流入・流出（選択期間内）')
monthly=pd.DataFrame({k:v.reindex(idx)['日別'].groupby(idx.to_period('M')).agg(lambda z:z.sum() if z.notna().all() else np.nan) for k,v in allseries.items()}).T
monthly.columns=monthly.columns.astype(str)
st.dataframe(monthly.round(2),use_container_width=True)
st.caption('開始日・基準日で月を切り取るため、月途中は部分集計です。')
st.download_button('日別資金・株価CSV',x.to_csv().encode('utf-8-sig'),f'{t}_flow.csv')
st.download_button('ランキングCSV',table.to_csv(index=False).encode('utf-8-sig'),'flow_ranking.csv')
report=(f'ETF資金動向 v1.3.0 基準日 {end.date()} グラフ期間 {start}〜{end.date()} 為替 {fx:.2f} 円 単位 {unit}\n'+table.round(2).to_string(index=False)+'\n【概算売買代金】\n'+trade.round(2).to_string(index=False)+'\n【短中期資金動向】\n'+multi.round(2).to_string(index=False)+'\n【月別】\n'+monthly.round(2).to_string()+'\n【選択ETF '+t+' 日別資金・株価】\n'+x[['日別','累積','5日','20日','加速','株価','RS指数']].round(3).to_string()+'\n【全ETF日別純流入】\n'+pd.DataFrame({k:v.reindex(idx)['日別'] for k,v in allseries.items()}).round(2).to_string()+'\n【公式取得診断】\n'+'\n'.join(k+': '+e for k,(v,e) in results.items()))
report += '\n【流入・流出分離：全ETF】\n'+split_table.round(2).to_string(index=False)+'\n【週別・月別分離】\n'+period_table.round(2).to_string(index=False)+'\n【選択ETF 日別分離】\n'+x[['流入','流出','累積流入','累積流出','流入5日','流出5日','流入加速','流出加速']].round(2).to_string()+'\n注：日別純額の正負別集計。同日内の総設定・総解約ではない。流出は絶対額。'
st.subheader('ChatGPT相談用レポート')
# JSON escape script delimiters, then use a user-initiated clipboard action.
payload=json.dumps(report,ensure_ascii=True).replace('<','\\u003c')
components.html("""<button id="copy" style="background:#2563eb;color:white;border:0;border-radius:8px;padding:14px;font-size:17px;width:100%">相談用データを一発コピー</button><div id="msg" role="status" style="font:14px sans-serif;margin-top:6px"></div><script>const report="""+payload+""";document.getElementById('copy').onclick=async()=>{let ok=false;try{await navigator.clipboard.writeText(report);ok=true}catch(e){const a=document.createElement('textarea');a.value=report;document.body.appendChild(a);a.select();try{ok=document.execCommand('copy')}catch(e){}a.remove()}document.getElementById('msg').textContent=ok?'コピーしました。ChatGPTに貼り付けてください。':'コピーできませんでした。下のテキスト欄またはダウンロードをご利用ください。';};</script>""",height=100)
st.text_area('相談用データ（手動コピー予備）',report,height=250)
st.download_button('相談用データ TXT',report.encode('utf-8'),'ETF_report.txt')
st.caption('出典：State Street公式NAV履歴、Yahoo Finance株価・為替。純流入推計＝口数差×前営業日NAV。大幅な口数・NAV変化は分割等の疑いとして除外。小規模な分割等は検出できない場合があります。現物設定・解約を含み、投資主体は不明です。')
