// Rain Lab: paste into a PRIVATE Google Sheet's Extensions > Apps Script.
const RESULTS = '實驗紀錄', CODES = '學生登入碼';
const HEADERS = ['提交時間','座號','報告編號','實驗次數','開口(cm)','雨量(mm/h)','降雨時間(秒)','預測','自製收集器(mL)','三個紙杯合計(mL)','結果','學生結論'];
function setup() {
  const ss=SpreadsheetApp.getActiveSpreadsheet();
  if(!ss) throw new Error('請從 Google 試算表的擴充功能開啟 Apps Script。');
  const props=PropertiesService.getScriptProperties();
  if(props.getProperty('RAIN_SHEET_ID') && props.getProperty('RAIN_SHEET_ID')!==ss.getId()) throw new Error('此程式已連接另一份試算表。');
  const result=ss.getSheetByName(RESULTS)||ss.insertSheet(RESULTS);
  if(!result.getLastRow()){result.getRange(1,1,1,HEADERS.length).setValues([HEADERS]);result.setFrozenRows(1);result.getRange(1,1,1,HEADERS.length).setFontWeight('bold').setBackground('#d9eaf4');result.setColumnWidth(12,300);}
  const codes=ss.getSheetByName(CODES)||ss.insertSheet(CODES);
  if(!codes.getLastRow()){
    const rows=[['座號','個人提交碼']];
    for(let i=1;i<=17;i++)rows.push([String(i).padStart(2,'0'),Utilities.getUuid().replace(/-/g,'').slice(0,12)]);
    codes.getRange(1,1,rows.length,2).setNumberFormat('@').setValues(rows);
    codes.setFrozenRows(1);codes.getRange(1,1,1,2).setFontWeight('bold');codes.autoResizeColumns(1,2);
  }
  props.setProperty('RAIN_SHEET_ID',ss.getId());
}
function doGet(){return page_('雨水實驗室','此服務只接收實驗報告，不能讀取學生答案。',false);}
function page_(heading,message,ok){
  return HtmlService.createHtmlOutput('<!doctype html><html lang="zh-Hant"><meta name="viewport" content="width=device-width,initial-scale=1"><body style="font:20px/1.7 system-ui;background:#edf5f8;color:#173b50;padding:24px"><main style="max-width:540px;margin:auto;background:white;padding:24px;border-radius:16px"><h1 style="color:'+(ok?'#187450':'#173b50')+'">'+heading+'</h1><p>'+message+'</p><p>請返回原本的雨水實驗室分頁。</p></main></body></html>').setTitle('雨水實驗室提交結果');
}
function doPost(e){
  const fail=()=>page_('未能提交','請檢查個人提交碼及實驗紀錄，或通知老師。',false);
  let lock;
  try{
    const p=e&&e.parameter;
    if(!p||!p.payload||p.payload.length>30000)return fail();
    const data=JSON.parse(p.payload);
    if(!data||typeof data.seat!=='string'||!/^(0[1-9]|1[0-7])$/.test(data.seat)||typeof data.code!=='string'||!/^[a-f0-9]{12}$/.test(data.code)||typeof data.conclusion!=='string'||!data.conclusion.trim()||data.conclusion.trim().length>500||!Array.isArray(data.records)||data.records.length<3||data.records.length>100)return fail();
    const ssid=PropertiesService.getScriptProperties().getProperty('RAIN_SHEET_ID');
    if(!ssid)return page_('尚未設定','請通知老師執行 setup。',false);
    const ss=SpreadsheetApp.openById(ssid), codes=ss.getSheetByName(CODES);
    const pairs=codes.getRange(2,1,17,2).getDisplayValues();
    if(!pairs.some(row=>row[0]===data.seat&&row[1]===data.code))return fail();
    const runs=data.records.map(x=>{
      if(!x||!Number.isInteger(x.d)||x.d<8||x.d>16||![60,120,180].includes(x.r)||![30,60,120].includes(x.t)||!['A','B'].includes(x.pred))throw new Error('Invalid run');
      const vol=d=>Math.min(180,Math.PI*(d/2)**2*x.r*x.t/36000);
      const a=Math.round(vol(x.d)*10)/10,b=Math.round(3*vol(6)*10)/10;
      return [x.d,x.r,x.t,x.pred,a,b,Math.abs(a-b)<0.05?'相同':a>b?'A':'B'];
    });
    const conclusion=data.conclusion.trim();
    const hash=Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,JSON.stringify([data.seat,runs,conclusion]),Utilities.Charset.UTF_8).map(b=>('0'+(b&255).toString(16)).slice(-2)).join('');
    lock=LockService.getScriptLock();
    if(!lock.tryLock(10000))return page_('暫時繁忙','請返回實驗室再提交一次。',false);
    const result=ss.getSheetByName(RESULTS);
    if(result.getLastRow()>1&&result.getRange(2,3,result.getLastRow()-1,1).createTextFinder(hash).matchEntireCell(true).findNext())return page_('✓ 已收妥','這份報告已儲存，不會重複新增。',true);
    const safe=/^[\s]*[=+\-@]/.test(conclusion)?"'"+conclusion:conclusion;
    const rows=runs.map((r,i)=>[new Date(),data.seat,hash,i+1,...r,safe]);
    const start=result.getLastRow()+1;
    result.getRange(start,2,rows.length,2).setNumberFormat('@');
    result.getRange(start,12,rows.length,1).setNumberFormat('@');
    result.getRange(start,1,rows.length,12).setValues(rows);
    SpreadsheetApp.flush();
    return page_('✓ 提交成功！','你的實驗紀錄及結論已交給老師。',true);
  }catch(err){return fail();}
  finally{if(lock&&lock.hasLock())lock.releaseLock();}
}
