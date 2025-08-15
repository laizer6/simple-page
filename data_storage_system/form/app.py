from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, session, flash, send_from_directory
from flask_sqlalchemy import SQLAlchemy
from flask_bcrypt import Bcrypt
from flask_socketio import SocketIO, emit, join_room, leave_room
from flask_mail import Mail, Message as MailMessage
from flask_dance.contrib.google import make_google_blueprint, google
from flask_caching import Cache
import os
import secrets
from datetime import timedelta
import random
from shutil import move

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your_secret_key_here'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///users.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
# Gmail SMTP configuration for Flask-Mail
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = 'your_gmail_address@gmail.com'  # Replace with your Gmail address
app.config['MAIL_PASSWORD'] = 'your_gmail_app_password'  # Replace with your Gmail app password
app.config['OAUTHLIB_INSECURE_TRANSPORT'] = True  # Remove in production!

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
socketio = SocketIO(app)
mail = Mail(app)
cache = Cache(app, config={'CACHE_TYPE': 'simple'})

google_bp = make_google_blueprint(
    client_id='GOOGLE_CLIENT_ID',  # Replace with your Google client ID
    client_secret='GOOGLE_CLIENT_SECRET',  # Replace with your Google client secret
    scope=["profile", "email"],
    redirect_url='/google_login'
)
app.register_blueprint(google_bp, url_prefix="/login")

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(128), nullable=False)
    profile_pic = db.Column(db.String(256), nullable=True)
    is_admin = db.Column(db.Boolean, default=False)
    badges = db.Column(db.PickleType, default=list)
    last_active = db.Column(db.DateTime, default=datetime.utcnow)
    email_verified = db.Column(db.Boolean, default=False)
    verification_token = db.Column(db.String(64), nullable=True)
    twofa_code = db.Column(db.String(8), nullable=True)
    twofa_expiry = db.Column(db.DateTime, nullable=True)
    # File versioning and trash bin support
    trash_folder = db.Column(db.String(256), nullable=True)

class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    recipient_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    content = db.Column(db.String(512))
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

class SharedFile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(256))
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    recipient_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

@app.before_request
def create_tables():
    db.create_all()
    # Create an admin user if not exists
    if not User.query.filter_by(email='admin@example.com').first():
        admin_pw = bcrypt.generate_password_hash('admin123').decode('utf-8')
        admin = User(email='admin@example.com', password=admin_pw, is_admin=True)
        db.session.add(admin)
        db.session.commit()

@app.route('/')
def home():
    return render_template('home.html')

# Email verification route
@app.route('/verify_email/<token>')
def verify_email(token):
    user = User.query.filter_by(verification_token=token).first()
    if user:
        user.email_verified = True
        user.verification_token = None
        db.session.commit()
        flash('Email verified!')
        return redirect(url_for('login'))
    else:
        flash('Invalid or expired verification link!')
        return redirect(url_for('login'))

# Send verification email after signup
@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        if User.query.filter_by(email=email).first():
            flash('Email already exists!')
            return redirect(url_for('signup'))
        hashed_pw = bcrypt.generate_password_hash(password).decode('utf-8')
        token = secrets.token_urlsafe(32)
        new_user = User(email=email, password=hashed_pw, email_verified=False, verification_token=token)
        db.session.add(new_user)
        db.session.commit()
        # Send verification email
        link = url_for('verify_email', token=token, _external=True)
        msg = MailMessage('Verify your email', sender=app.config['MAIL_USERNAME'], recipients=[email])
        msg.body = f'Click to verify your email: {link}'
        mail.send(msg)
        flash('Signup successful! Please check your email to verify your account.')
        return redirect(url_for('login'))
    return render_template('signup.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        user = User.query.filter_by(email=email).first()
        if user and bcrypt.check_password_hash(user.password, password):
            session['user_id'] = user.id
            flash('Login successful!')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid credentials!')
            return redirect(url_for('login'))
    return render_template('login.html')

# Remove or comment out the /twofa route and any 2FA logic elsewhere if not needed.

@cache.cached(timeout=60, key_prefix='dashboard')
@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user.last_active = datetime.utcnow()
    db.session.commit()
    # Show all uploaded files (from all users)
    all_files = []
    uploads_root = app.config['UPLOAD_FOLDER']
    preview_types = ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.pdf', '.txt']
    if os.path.exists(uploads_root):
        for folder in os.listdir(uploads_root):
            folder_path = os.path.join(uploads_root, folder)
            if os.path.isdir(folder_path):
                for file in os.listdir(folder_path):
                    ext = os.path.splitext(file)[1].lower()
                    preview_type = None
                    preview_content = None
                    if ext in ['.png', '.jpg', '.jpeg', '.gif', '.bmp']:
                        preview_type = 'image'
                    elif ext == '.pdf':
                        preview_type = 'pdf'
                    elif ext == '.txt':
                        preview_type = 'text'
                        try:
                            with open(os.path.join(folder_path, file), 'r', encoding='utf-8') as f:
                                preview_content = f.read(200)
                        except Exception:
                            preview_content = None
                    all_files.append({'user_folder': folder, 'filename': file, 'preview_type': preview_type, 'preview_content': preview_content})
    file_count = len(all_files)
    # Online users (active in last 5 minutes)
    from datetime import timedelta
    online_users = User.query.filter(User.last_active > datetime.utcnow() - timedelta(minutes=5)).all()
    all_users = User.query.all()
    # Last login (from activity.log)
    last_login = None
    if os.path.exists('activity.log'):
        with open('activity.log', 'r') as f:
            for line in reversed(f.readlines()):
                if f"{user.email} login" in line:
                    last_login = line.strip().split(' at ')[-1]
                    break
    # Admin analytics
    total_users = None
    most_active = None
    total_files = file_count
    storage_used = 0
    if user.is_admin:
        total_users = User.query.count()
        # Most active user (by upload count)
        user_uploads = {}
        if os.path.exists('activity.log'):
            with open('activity.log', 'r') as f:
                for line in f:
                    if 'uploaded' in line:
                        email = line.split(' uploaded')[0]
                        user_uploads[email] = user_uploads.get(email, 0) + 1
        if user_uploads:
            most_active = max(user_uploads, key=user_uploads.get)
        # Storage used
        for folder in os.listdir(uploads_root):
            folder_path = os.path.join(uploads_root, folder)
            if os.path.isdir(folder_path):
                for file in os.listdir(folder_path):
                    storage_used += os.path.getsize(os.path.join(folder_path, file))
        storage_used = round(storage_used / (1024 * 1024), 2)
    # Announcements (dynamic notifications)
    notifications = []
    if os.path.exists('activity.log'):
        with open('activity.log', 'r') as f:
            for line in reversed(f.readlines()):
                if 'uploaded' in line or 'reset password' in line:
                    notifications.append(line.strip())
                if len(notifications) >= 5:
                    break
    announcements = [
        "Welcome to the Data Storage System!",
        "Admins can manage users and view logs.",
        "Try uploading your first file!"
    ]
    # Recent activity (from activity.log)
    activity = []
    if os.path.exists('activity.log'):
        with open('activity.log', 'r') as f:
            if user.is_admin:
                activity = [line.strip() for line in f.readlines()[-10:]]
            else:
                activity = [line.strip() for line in f.readlines() if user.email in line][-10:]
    # Direct messages
    user_messages = Message.query.filter((Message.sender_id==user.id)|(Message.recipient_id==user.id)).order_by(Message.timestamp.desc()).limit(10).all()
    # File sharing
    user_files = []
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    if os.path.exists(user_folder):
        user_files = [{'filename': f} for f in os.listdir(user_folder)]
    shared_files = SharedFile.query.filter_by(recipient_id=user.id).all()
    # Activity feed (all activity)
    activity_feed = activity
    # Badges
    if not user.badges:
        user.badges = []
    # Recent logins (admin)
    recent_logins = []
    if user.is_admin and os.path.exists('activity.log'):
        with open('activity.log', 'r') as f:
            for line in reversed(f.readlines()):
                if 'login' in line:
                    recent_logins.append(line.strip())
                if len(recent_logins) >= 5:
                    break
    return render_template('dashboard.html', user=user, file_count=file_count, all_files=all_files, announcements=announcements, activity=activity, last_login=last_login, total_users=total_users, most_active=most_active, notifications=notifications, online_users=online_users, all_users=all_users, user_messages=user_messages, user_files=user_files, shared_files=shared_files, activity_feed=activity_feed, recent_logins=recent_logins, total_files=total_files, storage_used=storage_used)
# File preview route
@app.route('/preview/<filename>')
def preview(filename):
    user_folder = request.args.get('user')
    if not user_folder:
        return "User folder required", 400
    folder_path = os.path.join(app.config['UPLOAD_FOLDER'], user_folder)
    ext = os.path.splitext(filename)[1].lower()
    if ext in ['.png', '.jpg', '.jpeg', '.gif', '.bmp']:
        return send_from_directory(folder_path, filename)
    elif ext == '.pdf':
        return send_from_directory(folder_path, filename)
    elif ext == '.txt':
        return send_from_directory(folder_path, filename)
    else:
        return "Preview not supported", 400

# Direct messaging route
@app.route('/message', methods=['POST'])
def message():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    sender = User.query.get(session['user_id'])
    recipient_email = request.form['recipient']
    content = request.form['message']
    recipient = User.query.filter_by(email=recipient_email).first()
    if not recipient:
        flash('Recipient not found!')
        return redirect(url_for('dashboard'))
    msg = Message(sender_id=sender.id, recipient_id=recipient.id, content=content)
    db.session.add(msg)
    db.session.commit()
    flash('Message sent!')
    return redirect(url_for('dashboard'))

# File sharing route
@app.route('/share_file', methods=['POST'])
def share_file():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    owner = User.query.get(session['user_id'])
    filename = request.form['file']
    recipient_email = request.form['recipient']
    recipient = User.query.filter_by(email=recipient_email).first()
    if not recipient:
        flash('Recipient not found!')
        return redirect(url_for('dashboard'))
    shared = SharedFile(filename=filename, owner_id=owner.id, recipient_id=recipient.id)
    db.session.add(shared)
    db.session.commit()
    flash('File shared!')
    return redirect(url_for('dashboard'))

# Search route
@app.route('/search')
def search():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    q = request.args.get('q', '').lower()
    # Search files
    files = []
    uploads_root = app.config['UPLOAD_FOLDER']
    if os.path.exists(uploads_root):
        for folder in os.listdir(uploads_root):
            folder_path = os.path.join(uploads_root, folder)
            if os.path.isdir(folder_path):
                for file in os.listdir(folder_path):
                    if q in file.lower():
                        files.append({'user_folder': folder, 'filename': file})
    # Search users
    users = User.query.filter(User.email.ilike(f'%{q}%')).all()
    # Search messages
    messages = Message.query.filter(Message.content.ilike(f'%{q}%')).all()
    return render_template('search_results.html', files=files, users=users, messages=messages, q=q)

# File upload/download
@app.route('/upload', methods=['GET', 'POST'])
def upload():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    os.makedirs(user_folder, exist_ok=True)
    versions_folder = os.path.join(user_folder, 'versions')
    os.makedirs(versions_folder, exist_ok=True)
    if request.method == 'POST':
        file = request.files.get('file')
        if file and file.filename:
            filename = secure_filename(file.filename)
            file_path = os.path.join(user_folder, filename)
            # If file exists, move to versions folder with timestamp
            if os.path.exists(file_path):
                import time
                ts = int(time.time())
                versioned_name = f"{filename}.v{ts}"
                os.rename(file_path, os.path.join(versions_folder, versioned_name))
            file.save(file_path)
            # Log activity
            with open('activity.log', 'a') as f:
                f.write(f"{user.email} uploaded {filename} at {datetime.now()}\n")
            flash('File uploaded!')
            return redirect(url_for('dashboard'))
        else:
            flash('No file selected!')
    files = os.listdir(user_folder)
    return render_template('upload.html', user=user, files=files)

@app.route('/download/<filename>')
def download(filename):
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    return send_from_directory(user_folder, filename, as_attachment=True)
@app.route('/profile')
def profile():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    # Load activity log
    activity = []
    if os.path.exists('activity.log'):
        with open('activity.log', 'r') as f:
            activity = [line.strip() for line in f.readlines() if user.email in line]
    return render_template('profile.html', user=user, activity=activity)

# Edit Profile (with profile picture upload)
from werkzeug.utils import secure_filename
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'static', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

@app.route('/edit_profile', methods=['GET', 'POST'])
def edit_profile():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    if request.method == 'POST':
        new_email = request.form['email']
        new_password = request.form['password']
        file = request.files.get('profile_pic')
        if new_email != user.email and User.query.filter_by(email=new_email).first():
            flash('Email already exists!')
            return redirect(url_for('edit_profile'))
        user.email = new_email
        if new_password:
            user.password = bcrypt.generate_password_hash(new_password).decode('utf-8')
        if file and file.filename:
            filename = secure_filename(file.filename)
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            user.profile_pic = f'uploads/{filename}'
        db.session.commit()
        flash('Profile updated!')
        return redirect(url_for('profile'))
    return render_template('edit_profile.html', user=user)

# Delete Account
@app.route('/delete_account', methods=['POST'])
def delete_account():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    db.session.delete(user)
    db.session.commit()
    session.pop('user_id', None)
    flash('Account deleted!')
    # Log activity
    with open('activity.log', 'a') as f:
        f.write(f"{user.email} deleted account\n")
    return redirect(url_for('signup'))

# Password reset via email
@app.route('/reset_password', methods=['GET', 'POST'])
def reset_password():
    if request.method == 'POST':
        email = request.form['email']
        user = User.query.filter_by(email=email).first()
        if not user:
            flash('No user with that email!')
            return redirect(url_for('reset_password'))
        token = secrets.token_urlsafe(32)
        user.verification_token = token
        db.session.commit()
        link = url_for('set_new_password', token=token, _external=True)
        msg = MailMessage('Reset your password', sender=app.config['MAIL_USERNAME'], recipients=[email])
        msg.body = f'Click to reset your password: {link}'
        mail.send(msg)
        flash('Password reset link sent! Check your email.')
        return redirect(url_for('login'))
    return render_template('reset_password.html')

@app.route('/set_new_password/<token>', methods=['GET', 'POST'])
def set_new_password(token):
    user = User.query.filter_by(verification_token=token).first()
    if not user:
        flash('Invalid or expired link!')
        return redirect(url_for('login'))
    if request.method == 'POST':
        new_password = request.form['password']
        user.password = bcrypt.generate_password_hash(new_password).decode('utf-8')
        user.verification_token = None
        db.session.commit()
        flash('Password reset! You can now log in.')
        return redirect(url_for('login'))
    return render_template('set_new_password.html')

# Admin Controls: List all users
@app.route('/admin/users')
def admin_users():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    if not user.is_admin:
        flash('Admin access required!')
        return redirect(url_for('dashboard'))
    users = User.query.all()
    return render_template('admin_users.html', users=users)
@app.route('/logout')
def logout():
    session.pop('user_id', None)
    flash('Logged out!')
    return redirect(url_for('login'))

# Real-time user presence
active_users = set()

@socketio.on('connect')
def handle_connect():
    user_id = session.get('user_id')
    if user_id:
        active_users.add(user_id)
        emit('user_list', list(active_users), broadcast=True)

@socketio.on('disconnect')
def handle_disconnect():
    user_id = session.get('user_id')
    if user_id and user_id in active_users:
        active_users.remove(user_id)
        emit('user_list', list(active_users), broadcast=True)

# Real-time chat
@socketio.on('send_message')
def handle_send_message(data):
    emit('receive_message', data, broadcast=True)

# Real-time notifications
@socketio.on('notify')
def handle_notify(data):
    emit('notification', data, broadcast=True)

# File versioning and trash bin support
@app.route('/delete_file/<filename>', methods=['POST'])
def delete_file(filename):
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    trash_folder = os.path.join(user_folder, 'trash')
    os.makedirs(trash_folder, exist_ok=True)
    file_path = os.path.join(user_folder, filename)
    if os.path.exists(file_path):
        move(file_path, os.path.join(trash_folder, filename))
        flash('File moved to trash!')
    else:
        flash('File not found!')
    return redirect(url_for('dashboard'))

@app.route('/restore_file/<filename>', methods=['POST'])
def restore_file(filename):
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    trash_folder = os.path.join(user_folder, 'trash')
    file_path = os.path.join(trash_folder, filename)
    if os.path.exists(file_path):
        move(file_path, os.path.join(user_folder, filename))
        flash('File restored!')
    else:
        flash('File not found in trash!')
    return redirect(url_for('dashboard'))

@app.route('/trash')
def trash():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    trash_folder = os.path.join(user_folder, 'trash')
    files = []
    if os.path.exists(trash_folder):
        files = os.listdir(trash_folder)
    return render_template('trash.html', user=user, files=files)

@app.route('/versions/<filename>')
def versions(filename):
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    versions_folder = os.path.join(user_folder, 'versions')
    versions = []
    if os.path.exists(versions_folder):
        for f in os.listdir(versions_folder):
            if f.startswith(filename + '.v'):
                versions.append(f)
    return render_template('versions.html', user=user, filename=filename, versions=versions)

@app.route('/restore_version/<filename>/<version>', methods=['POST'])
def restore_version(filename, version):
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{user.id}')
    versions_folder = os.path.join(user_folder, 'versions')
    version_path = os.path.join(versions_folder, version)
    file_path = os.path.join(user_folder, filename)
    if os.path.exists(version_path):
        # Move current file to versions as backup
        if os.path.exists(file_path):
            import time
            ts = int(time.time())
            os.rename(file_path, os.path.join(versions_folder, f"{filename}.v{ts}"))
        os.rename(version_path, file_path)
        flash('Version restored!')
    else:
        flash('Version not found!')
    return redirect(url_for('dashboard'))

# REST API endpoints for files, users, and messages
from flask import jsonify

@app.route('/api/files', methods=['GET'])
def api_files():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    user = User.query.get(session['user_id'])
    uploads_root = app.config['UPLOAD_FOLDER']
    files = []
    if os.path.exists(uploads_root):
        for folder in os.listdir(uploads_root):
            folder_path = os.path.join(uploads_root, folder)
            if os.path.isdir(folder_path):
                for file in os.listdir(folder_path):
                    files.append({'user_folder': folder, 'filename': file})
    return jsonify({'files': files})

@app.route('/api/users', methods=['GET'])
def api_users():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    users = User.query.all()
    return jsonify({'users': [{'id': u.id, 'email': u.email, 'is_admin': u.is_admin} for u in users]})

@app.route('/api/messages', methods=['GET'])
def api_messages():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    user = User.query.get(session['user_id'])
    messages = Message.query.filter((Message.sender_id==user.id)|(Message.recipient_id==user.id)).order_by(Message.timestamp.desc()).all()
    return jsonify({'messages': [{'sender_id': m.sender_id, 'recipient_id': m.recipient_id, 'content': m.content, 'timestamp': m.timestamp.isoformat()} for m in messages]})

@app.route('/google_login')
def google_login():
    if not google.authorized:
        return redirect(url_for('google.login'))
    resp = google.get("/oauth2/v2/userinfo")
    if not resp.ok:
        flash('Failed to fetch user info from Google.')
        return redirect(url_for('login'))
    info = resp.json()
    email = info["email"]
    user = User.query.filter_by(email=email).first()
    if not user:
        user = User(email=email, password='', email_verified=True)
        db.session.add(user)
        db.session.commit()
    session['user_id'] = user.id
    flash('Logged in with Google!')
    return redirect(url_for('dashboard'))

@app.route('/admin/maintenance')
def admin_maintenance():
    if 'user_id' not in session:
        flash('Please log in first!')
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    if not user.is_admin:
        flash('Admin access required!')
        return redirect(url_for('dashboard'))
    # System info
    import shutil, platform
    total, used, free = shutil.disk_usage('.')
    sysinfo = {
        'platform': platform.platform(),
        'disk_total': total // (1024*1024),
        'disk_used': used // (1024*1024),
        'disk_free': free // (1024*1024)
    }
    # User/file stats
    user_count =  User.query.count()
    file_count = 0
    uploads_root = app.config['UPLOAD_FOLDER']
    if os.path.exists(uploads_root):
        for folder in os.listdir(uploads_root):
            folder_path = os.path.join(uploads_root, folder)
            if os.path.isdir(folder_path):
                file_count += len(os.listdir(folder_path))
    return render_template('admin_maintenance.html', user=user, sysinfo=sysinfo, user_count=user_count, file_count=file_count)

if __name__ == '__main__':
    socketio.run(app, debug=True)
