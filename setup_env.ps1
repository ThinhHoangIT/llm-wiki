cd "d:\side project\llmwiki\api"
Remove-Item -Recurse -Force .venv -ErrorAction Ignore
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt

cd "d:\side project\llmwiki\mcp"
Remove-Item -Recurse -Force .venv -ErrorAction Ignore
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
