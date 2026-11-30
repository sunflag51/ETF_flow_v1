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
import yfinance as yf

FUNDS = dict(SPY='S&P500', XLK='情報技術', XLC='通信サービス', XLY='一般消費財', XLP='生活必需品', XLV='ヘルスケア', XLU='公益事業', XLF='金融', XLI='資本財', XLB='素材', XLE='エネルギー', XLRE='不動産')
BASE='https://www.ssga.com/us/en/intermediary/etfs/library-content/products/fund-data/etfs/us/navhistory-daily-us-{}.xlsx'
st.set_page_config(page_title='ETF資金動向 v1.1.0',layout='wide')
st.title('ETF資金流入・流出 v1.1.0')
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
end=st.date_input('分析基準日（米国取引日）',value=calendar[-1].date(),min_value=calendar[0].date(),max_value=calendar[-1].date())
cal=calendar[calendar<=pd.Timestamp(end)]
if not len(cal): st.stop()
end=cal[-1]; st.write(f'比較基準日：{end.date()}（全ETF共通）')
window=st.selectbox('集計期間（営業日）',[1,5,20,60],index=2)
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
t=st.selectbox('詳しく見るETF',list(FUNDS),format_func=lambda t:f'{t} {FUNDS[t]}')
r=summary(t); st.subheader(f'{t} の資金動向')
if pd.notna(r['純流入 億円']):
    f=r['純流入 億円']; st.metric(f'{window}営業日の純流入・流出（推計）',f'{f:+,.2f} 億円'); st.write(f'{abs(f):,.2f}億円相当の'+('純設定（流入）' if f>0 else '純解約（流出）' if f<0 else '純増減なし')+'。株価上昇や機関投資家の購入を保証するものではありません。')
else: st.warning('必要な営業日のデータが揃っていません。純流入額は表示しません。')
if t in flows:
    a=flows[t].loc[:end].tail(120).copy(); a['億円']=a.flow*fx/1e8; a['方向']=np.where(a.flow>=0,'流入','流出'); st.plotly_chart(px.bar(a.reset_index(),x='date',y='億円',color='方向',color_discrete_map={'流入':'#d62728','流出':'#16834b'},template='plotly_white',title='日別純資金流入・流出'),use_container_width=True)
    if a.flow.notna().all(): st.plotly_chart(px.line(a.assign(累積億円=a['億円'].cumsum()).reset_index(),x='date',y='累積億円',template='plotly_white'),use_container_width=True)
    else: st.info('累積グラフは欠損があるため停止。')
    st.download_button('日別資金データ CSV',a.to_csv().encode('utf-8-sig'),f'{t}_flow.csv')
p=prices[t]
if not p.empty:
    p=p.loc[:end].tail(120).copy(); p['概算売買代金 億円']=p.Close*p.Volume*fx/1e8
    st.subheader('株価と売買代金（純流入とは別）'); st.plotly_chart(px.line(p,x=p.index,y='Close',template='plotly_white',title='株価 USD'),use_container_width=True); st.plotly_chart(px.bar(p,x=p.index,y='概算売買代金 億円',template='plotly_white'),use_container_width=True)
st.download_button('ランキングCSV',table.to_csv(index=False).encode('utf-8-sig'),'flow_ranking.csv')
st.text_area('ChatGPT相談用（コピーしてください）',f'ETF資金動向 v1.1.0 基準日 {end.date()} {window}営業日 為替 {fx} 円\n'+table.round(2).to_string(index=False)+'\n【概算売買代金】\n'+trade.round(2).to_string(index=False)+'\n【公式取得診断】\n'+'\n'.join(t+': '+e for t,(a,e) in results.items()),height=350)
st.caption('出典：State Street公式NAV履歴、Yahoo Finance株価・為替。純流入推計＝口数差×前営業日NAV。大幅な口数・NAV変化は分割等の疑いとして除外。小規模な分割等は検出できない場合があります。現物設定・解約を含み、投資主体は不明です。')
