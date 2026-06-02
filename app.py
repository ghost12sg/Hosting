import os
import signal
import subprocess
import zipfile
import shutil
import multiprocessing
import re  # Added for parsing imports
import json  # Added for user data storage
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_from_directory, jsonify
from werkzeug.utils import secure_filename
from datetime import datetime
import sys
import psutil  # Add this import at top
import time

app = Flask(__name__)
app.secret_key = "super_secret_key_for_hosting_platform"

# Configurations
UPLOAD_FOLDER = 'hosted_apps'
USER_DATA_FILE = 'users.json'  # File to store user data
HOSTED_FILES_FILE = 'hosted_files.json'  # New: File to store hosted apps data
ALLOWED_EXTENSIONS = {'zip', 'py'}  # Added 'py' extension
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Load users from file
def load_users():
    """Load users from JSON file"""
    if os.path.exists(USER_DATA_FILE):
        try:
            with open(USER_DATA_FILE, 'r') as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_users():
    """Save users to JSON file"""
    with open(USER_DATA_FILE, 'w') as f:
        json.dump(users, f)

# Load hosted files from file
def load_hosted_files():
    """Load hosted files from JSON file"""
    if os.path.exists(HOSTED_FILES_FILE):
        try:
            with open(HOSTED_FILES_FILE, 'r') as f:
                return json.load(f)
        except:
            return []
    return []

def save_hosted_files():
    """Save hosted files to JSON file"""
    with open(HOSTED_FILES_FILE, 'w') as f:
        json.dump(hosted_files, f, indent=4)

# Initialize users and hosted_files from files
users = load_users()
hosted_files = load_hosted_files()  # Load from file instead of empty list

# Add default admin user if not exists
if "admin" not in users:
    users["admin"] = {"password": "admin@12", "email": "admin@admin.com", "role": "admin", "limit": 100, "plan": "Premium"}
    save_users()

running_processes = {}  # {app_id: process_object}
process_pids = {}  # {app_id: pid} for memory tracking

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

# Function to get memory usage for an app
def get_memory_usage_for_app(app_id):
    """Get real memory usage for an app in MB"""
    try:
        if app_id in process_pids:
            pid = process_pids[app_id]
            try:
                process = psutil.Process(pid)
                memory_info = process.memory_info()
                # Convert to MB
                memory_mb = memory_info.rss / (1024 * 1024)
                return f"{memory_mb:.1f}"
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        
        # Fallback: Get by checking all processes for app's directory
        app_meta = next((f for f in hosted_files if f['id'] == app_id), None)
        if app_meta and 'filepath' in app_meta:
            total_memory = 0
            app_path = app_meta['filepath'] if app_meta['type'] == 'py' else os.path.dirname(app_meta['filepath'])
            
            for proc in psutil.process_iter(['pid', 'name', 'memory_info', 'cmdline']):
                try:
                    if proc.info['cmdline']:
                        cmdline = ' '.join(proc.info['cmdline'])
                        if app_path in cmdline or app_id in cmdline:
                            total_memory += proc.info['memory_info'].rss / (1024 * 1024)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            
            if total_memory > 0:
                return f"{total_memory:.1f}"
    except Exception as e:
        print(f"Error getting memory for {app_id}: {e}")
    
    return "0.0"

# Function to get total system memory usage
def get_total_memory_usage():
    """Get total memory usage of all hosted apps"""
    total_memory = 0
    for app_id in running_processes:
        try:
            memory_str = get_memory_usage_for_app(app_id)
            memory_mb = float(memory_str)
            total_memory += memory_mb
        except:
            pass
    return f"{total_memory:.1f}"

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def install_python_requirements(filepath):
    """Automatically install Python dependencies from .py file"""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Find all imports
        imports = re.findall(r'^(?:import|from)\s+(\w+)', content, re.MULTILINE)
        
        # Standard Python libraries that don't need installation
        standard_libs = [
            'os', 'sys', 'time', 're', 'json', 'threading', 'math', 'random',
            'datetime', 'collections', 'itertools', 'functools', 'hashlib',
            'base64', 'string', 'decimal', 'fractions', 'statistics', 'typing',
            'csv', 'html', 'xml', 'urllib', 'http', 'email', 'ssl', 'socket',
            'logging', 'pathlib', 'pickle', 'sqlite3', 'ssl', 'subprocess',
            'multiprocessing', 'queue', 'enum', 'argparse', 'getpass', 'glob',
            'gzip', 'tarfile', 'zipfile', 'shutil', 'tempfile', 'fnmatch',
            'weakref', 'abc', 'copy', 'pprint', 'textwrap', 'bisect', 'heapq',
            'array', 'struct', 'readline', 'rlcompleter', 'atexit', 'signal'
        ]
        
        # Install non-standard imports
        installed_libs = []
        for lib in set(imports):
            if lib not in standard_libs:
                try:
                    print(f"Installing {lib}...")
                    result = subprocess.run([sys.executable, "-m", "pip", "install", lib], 
                                          capture_output=True, text=True)
                    if result.returncode == 0:
                        installed_libs.append(lib)
                    else:
                        print(f"Failed to install {lib}: {result.stderr}")
                except Exception as e:
                    print(f"Error installing {lib}: {e}")
        
        if installed_libs:
            print(f"Successfully installed: {', '.join(installed_libs)}")
            
    except Exception as e:
        print(f"Error installing requirements: {e}")

def run_python_file(filepath, app_id):
    """Run a single Python file"""
    try:
        # Install dependencies first
        install_python_requirements(filepath)
        
        # Run the Python file
        proc = subprocess.Popen([sys.executable, filepath], 
                              stdout=subprocess.PIPE, 
                              stderr=subprocess.PIPE)
        
        # Store process info
        running_processes[app_id] = proc
        process_pids[app_id] = proc.pid
        
        # Update status in hosted_files
        for file_meta in hosted_files:
            if file_meta['id'] == app_id:
                file_meta['status'] = 'Running'
                file_meta['pid'] = proc.pid
                break
        
        save_hosted_files()  # Save updated status
        
        print(f"Started Python file {app_id} with PID: {proc.pid}")
        
        # Wait for process to complete
        stdout, stderr = proc.communicate()
        
        if stdout:
            print(f"Output from {app_id}: {stdout.decode()}")
        if stderr and proc.returncode != 0:
            print(f"Error in {app_id}: {stderr.decode()}")
            
    except Exception as e:
        print(f"Error running Python file {app_id}: {e}")
    finally:
        # Clean up
        if app_id in running_processes:
            del running_processes[app_id]
        if app_id in process_pids:
            del process_pids[app_id]
        
        # Update status
        for file_meta in hosted_files:
            if file_meta['id'] == app_id:
                file_meta['status'] = 'Stopped'
                if 'pid' in file_meta:
                    del file_meta['pid']
                break
        
        save_hosted_files()  # Save updated status

def run_hosted_app(app_path, app_id):
    """Function to run in a separate process"""
    try:
        os.chdir(app_path)
        
        # 1. Install requirements if they exist
        req_path = 'requirements.txt'
        if os.path.exists(req_path):
            subprocess.run([sys.executable, "-m", "pip", "install", "-r", req_path], check=True)
        
        # 2. Find main file
        main_file = None
        for f in ['app.py', 'main.py', 'index.py', 'bot.py', 'run.py', 'sg.py', 'host.py']:
            if os.path.exists(f):
                main_file = f
                break
        
        if main_file:
            proc = subprocess.Popen([sys.executable, main_file])
            process_pids[app_id] = proc.pid
            return proc
    except Exception as e:
        print(f"Error running app {app_id}: {e}")
    
    return None

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        
        if not all([username, email, password, confirm_password]):
            flash("All fields are required!")
            return redirect(url_for('register'))

        if password != confirm_password:
            flash("Passwords do not match!")
            return redirect(url_for('register'))
            
        if username in users:
            flash("User already exists!")
        else:
            users[username] = {
                "password": password, 
                "email": email, 
                "role": "user", 
                "limit": 3,
                "plan": "Free"
            }
            save_users()  # Save to file
            flash("Registration successful!")
            return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user_data = users.get(username)
        
        if user_data and user_data["password"] == password:
            session['user'] = username
            session['role'] = user_data["role"]
            if user_data["role"] == "admin":
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('dashboard'))
        flash("Invalid credentials!")
    return render_template('login.html')

@app.route('/admin')
def admin_dashboard():
    if session.get('role') != 'admin':
        return redirect(url_for('login'))
    return render_template('admin.html', users=users, total_apps=len(hosted_files))

@app.route('/dashboard')
def dashboard():
    if 'user' not in session: return redirect(url_for('login'))
    
    user_name = session.get('user')
    if user_name not in users:
        session.clear()
        flash("Session expired. Please log in again.")
        return redirect(url_for('login'))
    
    user_files = [f for f in hosted_files if f.get('owner') == user_name]
    
    # Calculate user's total memory usage
    user_total_memory = 0
    for file in user_files:
        if file['status'] == 'Running':
            try:
                memory_usage = get_memory_usage_for_app(file['id'])
                memory_mb = float(memory_usage)
                user_total_memory += memory_mb
            except:
                pass
    
    # Add memory usage to each file
    for file in user_files:
        if file['status'] == 'Running':
            file['memory_usage'] = get_memory_usage_for_app(file['id'])
        else:
            file['memory_usage'] = '0.0'
    
    user_data = users[user_name]
    user_limit = user_data.get('limit', 3)
    
    return render_template('dashboard.html', 
                         files=user_files,
                         user=user_name,
                         user_data=user_data,
                         total_memory_usage=f"{user_total_memory:.1f}",
                         user_limit=user_limit)

@app.route('/upload', methods=['GET', 'POST'])
def upload():
    if 'user' not in session: return redirect(url_for('login'))
    
    user_name = session['user']
    user_data = users.get(user_name)
    
    if not user_data:
        session.clear()
        flash("Session expired, please login again.")
        return redirect(url_for('login'))
        
    current_count = len([f for f in hosted_files if f['owner'] == user_name])
    user_limit = user_data.get('limit', 3)
    
    if current_count >= user_limit:
        flash(f"Upload limit reached! ({user_limit} max)")
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        try:
            if 'file' not in request.files:
                flash("No file part in the request")
                return redirect(request.url)
            
            file = request.files['file']
            
            if file.filename == '':
                flash("No file selected")
                return redirect(request.url)

            if file and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                file_ext = filename.rsplit('.', 1)[1].lower()
                timestamp = int(datetime.now().timestamp())
                
                if file_ext == 'py':
                    # Handle Python file
                    app_id = f"py_{timestamp}"
                    app_path = os.path.join(app.config['UPLOAD_FOLDER'], app_id)
                    os.makedirs(app_path, exist_ok=True)
                    
                    filepath = os.path.join(app_path, filename)
                    file.save(filepath)
                    
                    hosted_files.append({
                        'id': app_id,
                        'name': filename,
                        'type': 'py',
                        'filepath': filepath,
                        'status': 'Stopped',
                        'owner': session['user'],
                        'files_list': [filename],
                        'created_at': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        'memory_usage': '0.0'
                    })
                    save_hosted_files()  # Save to file
                    flash("Python file uploaded successfully! Dependencies will be installed automatically when you start it.")
                    
                elif file_ext == 'zip':
                    # Handle ZIP file
                    app_id = f"zip_{timestamp}"
                    app_path = os.path.join(app.config['UPLOAD_FOLDER'], app_id)
                    
                    try:
                        os.makedirs(app_path)
                        zip_path = os.path.join(app_path, filename)
                        file.save(zip_path)
                        
                        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                            zip_ref.extractall(app_path)
                        
                        extracted_files = os.listdir(app_path)
                        
                        hosted_files.append({
                            'id': app_id,
                            'name': filename,
                            'type': 'zip',
                            'filepath': app_path,
                            'status': 'Stopped',
                            'owner': session['user'],
                            'files_list': extracted_files,
                            'created_at': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            'memory_usage': '0.0'
                        })
                        save_hosted_files()  # Save to file
                        flash("ZIP file uploaded and extracted successfully!")
                        
                    except (zipfile.BadZipFile, OSError) as e:
                        # Clean up directory if extraction fails
                        if os.path.exists(app_path):
                            shutil.rmtree(app_path)
                        flash(f"Error processing ZIP file: {str(e)}")
                        return redirect(request.url)
                
                return redirect(url_for('dashboard'))
            else:
                flash("Allowed file types are: zip, py")
                return redirect(request.url)
                
        except Exception as e:
            flash(f"An unexpected error occurred: {str(e)}")
            return redirect(request.url)
            
    return render_template('upload.html')

@app.route('/action/<app_id>/<action>')
def manage_app(app_id, action):
    if 'user' not in session: return redirect(url_for('login'))
    
    app_meta = next((f for f in hosted_files if f['id'] == app_id), None)
    if not app_meta: return "App not found", 404
    
    # Check if user owns this file
    if app_meta['owner'] != session['user'] and session.get('role') != 'admin':
        flash("Access denied!")
        return redirect(url_for('dashboard'))

    if action == 'start':
        if app_id not in running_processes:
            if app_meta['type'] == 'py':
                # Start Python file in a separate process
                p = multiprocessing.Process(target=run_python_file, args=(app_meta['filepath'], app_id))
                p.start()
                running_processes[app_id] = p
                app_meta['status'] = 'Running'
                save_hosted_files()  # Save updated status
                flash(f"Python file started! Dependencies are being installed automatically.")
            else:
                # Start ZIP app
                p = multiprocessing.Process(target=run_hosted_app, args=(app_meta['filepath'], app_id))
                p.start()
                running_processes[app_id] = p
                app_meta['status'] = 'Running'
                save_hosted_files()  # Save updated status
                flash(f"App {app_id} started!")
    
    elif action == 'stop':
        if app_id in running_processes:
            running_processes[app_id].terminate()
            if app_id in process_pids:
                del process_pids[app_id]
            del running_processes[app_id]
            app_meta['status'] = 'Stopped'
            save_hosted_files()  # Save updated status
            flash(f"App stopped!")
            
    elif action == 'delete':
        if app_id in running_processes:
            running_processes[app_id].terminate()
            if app_id in process_pids:
                del process_pids[app_id]
            del running_processes[app_id]
        
        # Delete files
        if os.path.exists(app_meta['filepath']):
            if app_meta['type'] == 'py':
                # Delete entire directory for Python file
                shutil.rmtree(os.path.dirname(app_meta['filepath']))
            else:
                # Delete entire directory for ZIP file
                shutil.rmtree(app_meta['filepath'])
        
        hosted_files.remove(app_meta)
        save_hosted_files()  # Save updated list
        flash(f"App deleted!")

    return redirect(url_for('dashboard'))

@app.route('/premium')
def premium():
    return render_template('premium.html')

@app.route('/logout')
def logout():
    # Stop all user's running processes on logout
    if 'user' in session:
        user_name = session['user']
        for app_id, process in list(running_processes.items()):
            app_meta = next((f for f in hosted_files if f['id'] == app_id), None)
            if app_meta and app_meta['owner'] == user_name:
                process.terminate()
                if app_id in process_pids:
                    del process_pids[app_id]
                del running_processes[app_id]
                # Update status
                for f in hosted_files:
                    if f['id'] == app_id:
                        f['status'] = 'Stopped'
                        break
        
        save_hosted_files()  # Save status changes
    
    session.pop('user', None)
    session.pop('role', None)
    
    return redirect(url_for('index'))

@app.route('/admin/user_files/<username>')
def admin_view_user_files(username):
    if session.get('role') != 'admin':
        return redirect(url_for('login'))
    
    if username not in users:
        flash(f"User {username} not found")
        return redirect(url_for('admin_dashboard'))
    
    user_files = [f for f in hosted_files if f.get('owner') == username]
    
    # Calculate memory usage for each file
    for file in user_files:
        if file['status'] == 'Running':
            file['memory_usage'] = get_memory_usage_for_app(file['id'])
        else:
            file['memory_usage'] = '0.0'
    
    user_data = users[username]
    
    return render_template('admin_user_files.html', 
                         username=username, 
                         user_data=user_data,
                         files=user_files)

@app.route('/admin/update_limit', methods=['POST'])
def admin_update_limit():
    if session.get('role') != 'admin': return redirect(url_for('login'))
    target_user = request.form.get('username')
    try:
        new_limit = int(request.form.get('limit'))
        if target_user in users:
            users[target_user]['limit'] = new_limit
            save_users()  # Save to file
            flash(f"Quota for {target_user} updated to {new_limit}")
    except Exception as e:
        flash(f"Update error: {str(e)}")
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/update_plan', methods=['POST'])
def admin_update_plan():
    if session.get('role') != 'admin': return redirect(url_for('login'))
    target_user = request.form.get('username')
    new_plan = request.form.get('plan')
    if target_user in users:
        users[target_user]['plan'] = new_plan
        save_users()  # Save to file
        flash(f"Plan for {target_user} updated to {new_plan}")
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/update_user', methods=['POST'])
def update_user():
    if session.get('role') != 'admin': return "Unauthorized", 403
    target_user = request.form.get('username')
    new_limit = int(request.form.get('limit'))
    new_plan = request.form.get('plan')
    
    if target_user in users:
        users[target_user]['limit'] = new_limit
        users[target_user]['plan'] = new_plan
        save_users()  # Save to file
        flash(f"Updated {target_user}: Limit={new_limit}, Plan={new_plan}")
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/download/<app_id>')
def admin_download(app_id):
    if session.get('role') != 'admin':
        flash("Unauthorized access")
        return redirect(url_for('login'))
    
    app_meta = next((f for f in hosted_files if f['id'] == app_id), None)
    if not app_meta:
        flash("File not found")
        return redirect(url_for('admin_dashboard'))
    
    if app_meta['type'] == 'py':
        return send_from_directory(os.path.dirname(app_meta['filepath']), 
                                 os.path.basename(app_meta['filepath']), 
                                 as_attachment=True)
    else:
        app_path = app_meta['filepath']
        zip_file = next((f for f in os.listdir(app_path) if f.endswith('.zip')), None)
        
        if not zip_file:
            flash("Original ZIP file not found")
            return redirect(url_for('admin_user_files', username=app_meta['owner']))
        
        return send_from_directory(app_path, zip_file, as_attachment=True)

@app.route('/admin/stop_all')
def admin_stop_all():
    if session.get('role') != 'admin':
        return redirect(url_for('login'))
    
    # Stop all running processes
    for app_id, process in list(running_processes.items()):
        process.terminate()
        if app_id in process_pids:
            del process_pids[app_id]
        del running_processes[app_id]
    
    # Update status in hosted_files
    for file_meta in hosted_files:
        if file_meta['status'] == 'Running':
            file_meta['status'] = 'Stopped'
            if 'pid' in file_meta:
                del file_meta['pid']
    
    save_hosted_files()  # Save status changes
    flash("All running apps stopped!")
    return redirect(url_for('admin_dashboard'))

@app.route('/api/memory_usage')
def api_memory_usage():
    """API endpoint to get real-time memory usage"""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    user_name = session['user']
    user_files = [f for f in hosted_files if f.get('owner') == user_name]
    
    memory_data = {}
    for file in user_files:
        if file['status'] == 'Running':
            memory_data[file['id']] = get_memory_usage_for_app(file['id'])
        else:
            memory_data[file['id']] = '0.0'
    
    return jsonify(memory_data)

if __name__ == "__main__":
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))