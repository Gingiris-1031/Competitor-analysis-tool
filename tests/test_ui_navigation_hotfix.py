import unittest,subprocess
from pathlib import Path
class NavigationHotfixTests(unittest.TestCase):
 def test_chinese_logo_is_home_link(self):
  text=Path('static/zh/index.html').read_text()
  self.assertIn('<a class="ac-brand" href="/zh/" aria-label="AnyRival 首页">AnyRival</a>',text)
 def test_language_preserves_safe_query_and_hash_not_credentials(self):
  js="""const assert=require('assert');const {languageDestination:f}=require('./static/assets/brand-vnext/navigation.js');assert.equal(f('/zh/','https://www.anyrival.com/?qa=ui469#features'),'/zh/?qa=ui469#features');assert.equal(f('/','https://www.anyrival.com/zh/?qa=ui469&utm_source=test&code=SECRET&access_token=SECRET&lang=zh#article/question'),'/?qa=ui469&utm_source=test&lang=en#article/question');"""
  subprocess.run(['node','-e',js],check=True)
