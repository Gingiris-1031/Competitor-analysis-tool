import ast
from pathlib import Path
import unittest
ROOT=Path(__file__).resolve().parents[1]
class WorkspaceCompatibility(unittest.IsolatedAsyncioTestCase):
 async def test_real_report_routes_keep_business_shell(self):
  tree=ast.parse((ROOT/'app.py').read_text());nodes=[n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name in ('shared_report_page','shared_report_page_zh')]
  for n in nodes:n.decorator_list=[];n.returns=None;[setattr(a,'annotation',None) for a in n.args.args]
  async def serve(path,job_id,zh):return path,job_id,zh
  meta={}
  async def lookup(job_id):return meta.get(job_id)
  scope={'_serve_report_shell':serve,'_lookup_report_meta':lookup};exec(compile(ast.Module(body=nodes,type_ignores=[]),'routes','exec'),scope)
  class Request:
   query_params={};headers={}
   class url:query=''
  self.assertEqual(await scope['shared_report_page']('abc',Request()),('static/workspace.html','abc',False))
  self.assertEqual(await scope['shared_report_page_zh']('abc',Request()),('static/zh/workspace.html','abc',True))
  meta['zhjob']={'product_name':'X','url':'','lang':'zh'}
  r=await scope['shared_report_page']('zhjob',Request())
  self.assertEqual((r.status_code,r.headers['location']),(302,'/zh/report/zhjob'))
  class FromZh(Request):
   query_params={'lang':'en'};headers={'referer':'https://www.anyrival.com/zh/report/zhjob'}
  self.assertEqual(await scope['shared_report_page']('zhjob',FromZh()),('static/workspace.html','zhjob',False))
 def test_workspace_preserves_business_inputs(self):
  for p in ['static/workspace.html','static/zh/workspace.html']:
   s=(ROOT/p).read_text()
   for ident in ['url-input','start-btn','auth-btn','credits-display','report-section']:self.assertIn('id="'+ident+'"',s)
   self.assertIn('noindex,follow',s)
 def test_no_automatic_paid_prefill(self):
  s=(ROOT/'static/js/app.js').read_text();block=s.split("const requestedUrl =")[1].split('const ossRepo')[0]
  self.assertNotIn('startAnalysis(',block)
  self.assertIn('mainUrlInput.value',block)
 def test_oss_continuation_uses_workspace(self):
  s=(ROOT/'static/js/oss-attribution-landing.js').read_text();self.assertIn("isZh ? '/zh/workspace.html' : '/workspace.html'",s);self.assertIn('oss_repo=',s)

 def test_language_switch_preserves_prefill_and_report(self):
  import subprocess,re,json
  for file,target,report in [('static/workspace.html','/zh/workspace.html','/zh/report/'),('static/zh/workspace.html','/workspace.html','/report/')]:
   text=(ROOT/file).read_text();code=re.search(r"document.getElementById\('lang-switch-btn'\)\.addEventListener\('click', function\(e\)\{(.*?)\n                  \}\);",text,re.S).group(1)
   for job,expected in [(None,target),('abc',report+'abc')]:
    suffix='&lang=en' if job and report=='/report/' else ''
    harness='const e={preventDefault(){}}; const location={origin:"https://www.anyrival.com",search:"?url=example.com&oss_repo=owner/repo&payment=success"};const window={currentJobId:'+json.dumps(job)+',location:{assign(v){console.log(v)}}};'+code
    value=subprocess.check_output(['node','-e',harness],text=True).strip()
    self.assertEqual(value,expected+'?url=example.com&oss_repo=owner%2Frepo'+suffix)
   self.assertIn('id="workspace-home"',text)

 def test_auth_callback_retains_existing_origin_allowlist(self):
  import re,subprocess,json
  auth=(ROOT/'static/js/auth.js').read_text()
  self.assertIn('redirectTo: window.location.origin }',auth)
  self.assertIn('emailRedirectTo: window.location.origin,',auth)
  for page,path,destination in [('static/index.html','/','/workspace.html'),('static/zh/index.html','/zh/','/zh/workspace.html')]:
   text=(ROOT/page).read_text();script=re.search(r'<head><script>(.*?)</script>',text,re.S).group(1)
   for query,fragment in [('?code=test-code',''),('','#access_token=test-token'),('','#report')]:
    harness='const location={pathname:'+json.dumps(path)+',search:'+json.dumps(query)+',hash:'+json.dumps(fragment)+',replace(v){console.log(v)}};'+script
    output=subprocess.check_output(['node','-e',harness],text=True).strip()
    self.assertEqual(output,'' if fragment=='#report' else destination+query+fragment)
