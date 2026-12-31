from flask import Flask, render_template, request, redirect, flash, session
from datetime import date
from functools import wraps
from database import get_db_connection
from email_config import (
    MAIL_SERVER,
    MAIL_PORT,
    MAIL_USE_TLS,
    MAIL_USERNAME,
    MAIL_PASSWORD
)
from werkzeug.utils import secure_filename
from apscheduler.schedulers.background import BackgroundScheduler
import mysql.connector
import smtplib
from email.message import EmailMessage
import os
import uuid


app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY")
PASSWORD = os.environ.get("APP_PASSWORD")

UPLOAD_FOLDER = os.path.join(
    app.root_path, "static", "uploads"
)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


# Check allowed photo extensions
def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


# Login protection
def login_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect("/login")
        return function(*args, **kwargs)
    return wrapper


# Send email notification
def send_email_notification(recipient, capsule_id):

    if not MAIL_USERNAME or not MAIL_PASSWORD:
        print("Email credentials are not configured.")
        return False

    if not recipient:
        print("Recipient email is missing.")
        return False

    message = EmailMessage()

    message["Subject"] = "Your Digital Time Capsule is Ready!"
    message["From"] = MAIL_USERNAME
    message["To"] = recipient

    message.set_content(
        f"""
Hello!

Your Digital Time Capsule (ID: {capsule_id})
has reached its opening date.

Your future message is ready!

Thank you for using Digital Time Capsule.
"""
    )

    try:
        with smtplib.SMTP_SSL(
            MAIL_SERVER,
            MAIL_PORT,
            timeout=30
        ) as server:

            server.login(MAIL_USERNAME, MAIL_PASSWORD)
            server.send_message(message)

        print("Email notification sent to:", recipient)
        return True

    except Exception as error:
        print("Email sending error:", error)
        return False


# Automatically check capsules
def check_capsules():

    db = None
    cursor = None

    try:
        db = get_db_connection()
        cursor = db.cursor(dictionary=True)

        cursor.execute("""
            SELECT id, recipient_email
            FROM capsules
            WHERE open_date <= CURDATE()
            AND notified = 0
        """)

        capsules = cursor.fetchall()

        for capsule in capsules:

            success = send_email_notification(
                capsule["recipient_email"],
                capsule["id"]
            )

            if success:

                cursor.execute("""
                    UPDATE capsules
                    SET notified = 1,
                        status = 'open'
                    WHERE id = %s
                """, (capsule["id"],))

                db.commit()

    except mysql.connector.Error as error:
        print("Scheduler database error:", error)

    finally:

        if cursor:
            cursor.close()

        if db:
            db.close()


# Background scheduler
scheduler = BackgroundScheduler()

scheduler.add_job(
    func=check_capsules,
    trigger="interval",
    minutes=1,
    id="capsule_email_notifications",
    replace_existing=True
)

if not scheduler.running:
    scheduler.start()


# Login route
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        password = request.form["password"]

        if PASSWORD and password == PASSWORD:

            db = None
            cursor = None

            try:
                db = get_db_connection()
                cursor = db.cursor()

                cursor.execute("""
                    INSERT INTO users (name, email, password)
                    VALUES (%s, %s, %s)
                    ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id)
                """, (
                    "Project User",
                    "user@digitaltimecapsule.local",
                    "local-demo-account"
                ))

                session["user_id"] = cursor.lastrowid
                session["logged_in"] = True

                db.commit()

                return redirect("/")

            except mysql.connector.Error as error:
                flash("Database error: " + str(error))

            finally:
                if cursor:
                    cursor.close()
                if db:
                    db.close()

        else:
            flash("Incorrect password! Try again.")

    return render_template("login.html")


# Logout route
@app.route("/logout")
def logout():

    session.clear()
    return redirect("/login")


# Homepage and capsule creation
@app.route("/", methods=["GET", "POST"])
@login_required
def home():

    if request.method == "POST":

        message = request.form["message"].strip()
        email = request.form["email"].strip()
        open_date = request.form["open_date"]
        photos = request.files.getlist("photos")

        if not message or not email or not open_date:
            flash("Please fill in all required fields.")
            return redirect("/")

        if open_date < date.today().isoformat():
            flash("Please select a future date.")
            return redirect("/")

        for photo in photos:

            if photo and photo.filename and not allowed_file(photo.filename):
                flash(
                    "Only PNG, JPG, JPEG, GIF and WEBP photos are allowed."
                )
                return redirect("/")

        db = None
        cursor = None

        try:

            db = get_db_connection()
            cursor = db.cursor()

            cursor.execute("""
                INSERT INTO capsules
                (user_id, title, message, open_date,
                 status, notified, recipient_email)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (
                session["user_id"],
                "My Future Message",
                message,
                open_date,
                "locked",
                False,
                email
            ))

            capsule_id = cursor.lastrowid

            for photo in photos:

                if photo and photo.filename:

                    original_name = secure_filename(photo.filename)
                    extension = original_name.rsplit(".", 1)[1].lower()

                    unique_name = str(uuid.uuid4()) + "." + extension

                    photo_path = os.path.join(
                        app.config["UPLOAD_FOLDER"],
                        unique_name
                    )

                    photo.save(photo_path)

                    database_path = "static/uploads/" + unique_name

                    cursor.execute("""
                        INSERT INTO capsule_images
                        (capsule_id, image_path)
                        VALUES (%s, %s)
                    """, (capsule_id, database_path))

            db.commit()

            flash(
                "Your time capsule has been created successfully! ❤️"
            )

        except mysql.connector.Error as error:

            if db:
                db.rollback()

            flash("Database error: " + str(error))

        finally:

            if cursor:
                cursor.close()

            if db:
                db.close()

        return redirect("/")

    return render_template(
        "index.html",
        today=date.today().isoformat()
    )


# Photo upload size error
@app.errorhandler(413)
def file_too_large(error):

    flash("The total photo upload size must not exceed 16 MB.")
    return redirect("/")


# Local application start
if __name__ == "__main__":

    app.run(
        debug=False,
        use_reloader=False
    )