import csv
import json
import sqlite3
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "grades.db"
REPORTS_DIR = BASE_DIR / "reports"


def score_to_grade(percentage: float) -> Tuple[str, float]:
    if percentage >= 90:
        return "A+", 10.0
    if percentage >= 80:
        return "A", 9.0
    if percentage >= 70:
        return "B+", 8.0
    if percentage >= 60:
        return "B", 7.0
    if percentage >= 50:
        return "C", 6.0
    if percentage >= 40:
        return "D", 5.0
    return "F", 0.0


@dataclass
class StudentSummary:
    student_id: str
    name: str
    department: str
    semester: str
    subjects_count: int
    total_obtained: float
    total_max: float
    percentage: float
    gpa: float
    letter_grade: str
    status: str


class GradeManager:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS students (
                    student_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    department TEXT NOT NULL DEFAULT 'General',
                    semester TEXT NOT NULL DEFAULT '1'
                );
                """
            )
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS marks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    student_id TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    obtained REAL NOT NULL CHECK (obtained >= 0),
                    max_marks REAL NOT NULL CHECK (max_marks > 0),
                    UNIQUE(student_id, subject),
                    FOREIGN KEY(student_id) REFERENCES students(student_id) ON DELETE CASCADE
                );
                """
            )

    def add_student(self, student_id: str, name: str, department: str = "General", semester: str = "1") -> None:
        sid = student_id.strip()
        cname = name.strip()
        if not sid or not cname:
            raise ValueError("Student ID and name are required.")
        with self.conn:
            self.conn.execute(
                "INSERT INTO students(student_id, name, department, semester) VALUES (?, ?, ?, ?);",
                (sid, cname, department.strip() or "General", semester.strip() or "1"),
            )

    def update_student(self, student_id: str, name: str, department: str, semester: str) -> None:
        sid = student_id.strip()
        cname = name.strip()
        if not cname:
            raise ValueError("Name cannot be empty.")
        with self.conn:
            cur = self.conn.execute(
                "UPDATE students SET name = ?, department = ?, semester = ? WHERE student_id = ?;",
                (cname, department.strip() or "General", semester.strip() or "1", sid),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Student '{sid}' not found.")

    def delete_student(self, student_id: str) -> None:
        sid = student_id.strip()
        with self.conn:
            cur = self.conn.execute("DELETE FROM students WHERE student_id = ?;", (sid,))
            if cur.rowcount == 0:
                raise KeyError(f"Student '{sid}' not found.")

    def list_students(self) -> List[sqlite3.Row]:
        cur = self.conn.execute("SELECT * FROM students ORDER BY name COLLATE NOCASE, student_id;")
        return list(cur.fetchall())

    def upsert_mark(self, student_id: str, subject: str, obtained: float, max_marks: float = 100.0) -> None:
        sid = student_id.strip()
        subj = subject.strip()
        if not subj:
            raise ValueError("Subject name is required.")
        if max_marks <= 0:
            raise ValueError("Max marks must be greater than 0.")
        if obtained < 0 or obtained > max_marks:
            raise ValueError(f"Marks must be between 0 and {max_marks}.")

        if not self.conn.execute("SELECT 1 FROM students WHERE student_id = ?;", (sid,)).fetchone():
            raise KeyError(f"Student '{sid}' not found.")

        with self.conn:
            self.conn.execute(
                """
                INSERT INTO marks(student_id, subject, obtained, max_marks)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(student_id, subject) DO UPDATE SET
                    obtained = excluded.obtained,
                    max_marks = excluded.max_marks;
                """,
                (sid, subj, float(obtained), float(max_marks)),
            )

    def delete_mark(self, student_id: str, subject: str) -> None:
        with self.conn:
            cur = self.conn.execute(
                "DELETE FROM marks WHERE student_id = ? AND LOWER(subject) = LOWER(?);",
                (student_id.strip(), subject.strip()),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Mark for '{subject}' not found for student '{student_id}'.")

    def get_marks(self, student_id: str) -> List[sqlite3.Row]:
        cur = self.conn.execute(
            "SELECT subject, obtained, max_marks FROM marks WHERE student_id = ? ORDER BY subject COLLATE NOCASE;",
            (student_id.strip(),),
        )
        return list(cur.fetchall())

    def get_student_summary(self, student_id: str) -> StudentSummary:
        stu = self.conn.execute(
            "SELECT * FROM students WHERE student_id = ?;", (student_id.strip(),)
        ).fetchone()
        if not stu:
            raise KeyError(f"Student '{student_id}' not found.")

        rows = self.get_marks(student_id)
        total_obtained = sum(float(r["obtained"]) for r in rows)
        total_max = sum(float(r["max_marks"]) for r in rows)
        pct = (total_obtained / total_max * 100.0) if total_max > 0 else 0.0
        grade, gpa = score_to_grade(pct) if rows else ("N/A", 0.0)
        status = "PASS" if (rows and pct >= 40.0) else ("NO MARKS" if not rows else "FAIL")

        return StudentSummary(
            student_id=stu["student_id"],
            name=stu["name"],
            department=stu["department"],
            semester=stu["semester"],
            subjects_count=len(rows),
            total_obtained=round(total_obtained, 2),
            total_max=round(total_max, 2),
            percentage=round(pct, 2),
            gpa=gpa,
            letter_grade=grade,
            status=status,
        )

    def class_statistics(self) -> Dict[str, object]:
        summaries = [self.get_student_summary(s["student_id"]) for s in self.list_students()]
        graded = [s for s in summaries if s.subjects_count > 0]
        if not graded:
            return {
                "total_students": len(summaries),
                "graded_students": 0,
                "average_percentage": 0.0,
                "median_percentage": 0.0,
                "min_percentage": 0.0,
                "max_percentage": 0.0,
                "average_gpa": 0.0,
                "pass_rate": 0.0,
            }

        pcts = [s.percentage for s in graded]
        gpas = [s.gpa for s in graded]
        passed = sum(1 for s in graded if s.status == "PASS")
        return {
            "total_students": len(summaries),
            "graded_students": len(graded),
            "average_percentage": round(statistics.mean(pcts), 2),
            "median_percentage": round(statistics.median(pcts), 2),
            "min_percentage": round(min(pcts), 2),
            "max_percentage": round(max(pcts), 2),
            "average_gpa": round(statistics.mean(gpas), 2),
            "pass_rate": round(passed / len(graded) * 100.0, 2),
        }

    def export_report_card(self, student_id: str, out_dir: Path = REPORTS_DIR) -> Tuple[Path, Path]:
        summary = self.get_student_summary(student_id)
        marks = self.get_marks(student_id)
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        txt_path = out_dir / f"report_{summary.student_id}.txt"
        csv_path = out_dir / f"report_{summary.student_id}.csv"

        lines = [
            "=" * 58,
            "STUDENT PERFORMANCE REPORT CARD",
            "=" * 58,
            f"Student ID : {summary.student_id}",
            f"Name       : {summary.name}",
            f"Department : {summary.department}   Semester: {summary.semester}",
            "-" * 58,
            f"{'Subject':<24} {'Obtained':>10} {'Max':>10} {'%':>10}",
            "-" * 58,
        ]
        for r in marks:
            sp = (float(r["obtained"]) / float(r["max_marks"]) * 100.0) if r["max_marks"] else 0.0
            lines.append(f"{r['subject']:<24} {r['obtained']:>10.2f} {r['max_marks']:>10.2f} {sp:>9.1f}%")
        lines.extend(
            [
                "-" * 58,
                f"Total Marks : {summary.total_obtained:.2f} / {summary.total_max:.2f}",
                f"Percentage  : {summary.percentage:.2f}%",
                f"GPA (10-pt) : {summary.gpa:.1f}",
                f"Grade       : {summary.letter_grade}   Status: {summary.status}",
                "=" * 58,
            ]
        )
        txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["student_id", "name", "department", "semester", "subject", "obtained", "max_marks"])
            for r in marks:
                writer.writerow([summary.student_id, summary.name, summary.department, summary.semester, r["subject"], r["obtained"], r["max_marks"]])
            writer.writerow([])
            writer.writerow(["total_obtained", "total_max", "percentage", "gpa", "grade", "status"])
            writer.writerow([summary.total_obtained, summary.total_max, summary.percentage, summary.gpa, summary.letter_grade, summary.status])

        return txt_path, csv_path

    def export_class_summary_json(self, out_path: Path = REPORTS_DIR / "class_summary.json") -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        summaries = [self.get_student_summary(s["student_id"]).__dict__ for s in self.list_students()]
        summaries.sort(key=lambda x: (-x["percentage"], x["name"].lower()))
        payload = {"statistics": self.class_statistics(), "rankings": summaries}
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return out_path

    def close(self) -> None:
        self.conn.close()


def run_cli() -> None:
    mgr = GradeManager()
    try:
        while True:
            print("\n=== Student Grade Management System ===")
            print("1. Add Student")
            print("2. Update Student")
            print("3. Delete Student")
            print("4. Add / Update Subject Marks")
            print("5. Delete Subject Mark")
            print("6. View Student Summaries & Rankings")
            print("7. Class-Wide Statistics")
            print("8. Export Report Card (TXT + CSV)")
            print("9. Exit")
            choice = input("Choose (1-9): ").strip()

            try:
                if choice == "1":
                    mgr.add_student(
                        input("Student ID: "),
                        input("Name: "),
                        input("Department [General]: ") or "General",
                        input("Semester [1]: ") or "1",
                    )
                    print("Student added.")
                elif choice == "2":
                    sid = input("Student ID: ").strip()
                    mgr.update_student(
                        sid,
                        input("New Name: "),
                        input("Department [General]: ") or "General",
                        input("Semester [1]: ") or "1",
                    )
                    print("Student updated.")
                elif choice == "3":
                    mgr.delete_student(input("Student ID to delete: "))
                    print("Student and associated marks deleted.")
                elif choice == "4":
                    mgr.upsert_mark(
                        input("Student ID: "),
                        input("Subject: "),
                        float(input("Obtained marks: ")),
                        float(input("Max marks [100]: ") or "100"),
                    )
                    print("Marks saved.")
                elif choice == "5":
                    mgr.delete_mark(input("Student ID: "), input("Subject: "))
                    print("Mark deleted.")
                elif choice == "6":
                    rows = [mgr.get_student_summary(s["student_id"]) for s in mgr.list_students()]
                    rows.sort(key=lambda x: (-x.percentage, x.name.lower()))
                    print(f"\n{'Rank':<5} {'ID':<10} {'Name':<20} {'%':>7} {'GPA':>5} {'Grade':<5} {'Status'}")
                    print("-" * 70)
                    for idx, s in enumerate(rows, start=1):
                        print(f"{idx:<5} {s.student_id:<10} {s.name[:19]:<20} {s.percentage:>6.2f}% {s.gpa:>5.1f} {s.letter_grade:<5} {s.status}")
                elif choice == "7":
                    stats = mgr.class_statistics()
                    for k, v in stats.items():
                        print(f"  {k}: {v}")
                elif choice == "8":
                    sid = input("Student ID: ").strip()
                    txt_p, csv_p = mgr.export_report_card(sid)
                    json_p = mgr.export_class_summary_json()
                    print(f"Exported:\n  {txt_p}\n  {csv_p}\n  {json_p}")
                elif choice == "9":
                    break
                else:
                    print("Invalid choice.")
            except (ValueError, KeyError, sqlite3.IntegrityError) as exc:
                print(f"Error: {exc}")
    finally:
        mgr.close()


def run_gui() -> None:
    import tkinter as tk
    from tkinter import messagebox, ttk

    mgr = GradeManager()
    root = tk.Tk()
    root.title("Student Grade Management System")
    root.geometry("1020x580")

    top = ttk.Frame(root, padding=10)
    top.pack(fill="both", expand=True)

    left = ttk.LabelFrame(top, text="Students & Summaries", padding=6)
    left.pack(side="left", fill="both", expand=True)

    cols = ("id", "name", "dept", "sem", "pct", "gpa", "grade", "status")
    tree = ttk.Treeview(left, columns=cols, show="headings", height=18)
    headers = {"id": "ID", "name": "Name", "dept": "Dept", "sem": "Sem", "pct": "%", "gpa": "GPA", "grade": "Grade", "status": "Status"}
    widths = {"id": 80, "name": 175, "dept": 90, "sem": 50, "pct": 70, "gpa": 60, "grade": 65, "status": 80}
    for c in cols:
        tree.heading(c, text=headers[c])
        tree.column(c, width=widths[c], anchor="center" if c in ("sem", "pct", "gpa", "grade", "status") else "w")
    tree.pack(fill="both", expand=True)

    right = ttk.LabelFrame(top, text="Subject Marks & Actions", padding=10)
    right.pack(side="right", fill="y", padx=(10, 0))

    stats_var = tk.StringVar(value="")
    ttk.Label(right, textvariable=stats_var, justify="left", font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 8))

    marks_tree = ttk.Treeview(right, columns=("subject", "obtained", "max"), show="headings", height=10)
    for c, w in (("subject", 150), ("obtained", 70), ("max", 70)):
        marks_tree.heading(c, text=c.capitalize())
        marks_tree.column(c, width=w, anchor="center")
    marks_tree.pack(fill="x", pady=(0, 8))

    def refresh_all(*_e: object) -> None:
        sel = tree.selection()
        selected_id = sel[0] if sel else None
        tree.delete(*tree.get_children())
        summaries = [mgr.get_student_summary(s["student_id"]) for s in mgr.list_students()]
        summaries.sort(key=lambda x: (-x.percentage, x.name.lower()))
        for s in summaries:
            tree.insert("", "end", iid=s.student_id, values=(s.student_id, s.name, s.department, s.semester, f"{s.percentage:.2f}", f"{s.gpa:.1f}", s.letter_grade, s.status))
        if selected_id and tree.exists(selected_id):
            tree.selection_set(selected_id)
        refresh_marks()

        st = mgr.class_statistics()
        stats_var.set(
            f"Students: {st['total_students']} | Graded: {st['graded_students']}\n"
            f"Avg: {st['average_percentage']}% | Median: {st['median_percentage']}%\n"
            f"Avg GPA: {st['average_gpa']} | Pass Rate: {st['pass_rate']}%"
        )

    def refresh_marks(*_e: object) -> None:
        marks_tree.delete(*marks_tree.get_children())
        sel = tree.selection()
        if not sel:
            return
        for r in mgr.get_marks(sel[0]):
            marks_tree.insert("", "end", values=(r["subject"], r["obtained"], r["max_marks"]))

    def add_student_dialog() -> None:
        win = tk.Toplevel(root)
        win.title("Add Student")
        win.geometry("320x210")
        vars_map = {k: tk.StringVar() for k in ("id", "name", "dept", "sem")}
        vars_map["dept"].set("ECM")
        vars_map["sem"].set("5")
        for i, (lbl, var) in enumerate(vars_map.items()):
            ttk.Label(win, text=f"{lbl.upper()}:").grid(row=i, column=0, padx=10, pady=6, sticky="w")
            ttk.Entry(win, textvariable=var, width=24).grid(row=i, column=1, padx=10, pady=6)

        def submit() -> None:
            try:
                mgr.add_student(vars_map["id"].get(), vars_map["name"].get(), vars_map["dept"].get(), vars_map["sem"].get())
                refresh_all()
                win.destroy()
            except Exception as exc:
                messagebox.showerror("Error", str(exc), parent=win)

        ttk.Button(win, text="Save", command=submit).grid(row=4, column=1, sticky="e", padx=10, pady=10)

    def add_mark_dialog() -> None:
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Select Student", "Select a student first.")
            return
        sid = sel[0]
        win = tk.Toplevel(root)
        win.title(f"Add/Update Mark ({sid})")
        win.geometry("320x180")
        subj_v, obt_v, max_v = tk.StringVar(), tk.StringVar(), tk.StringVar(value="100")
        for i, (lbl, var) in enumerate((("Subject", subj_v), ("Obtained", obt_v), ("Max Marks", max_v))):
            ttk.Label(win, text=f"{lbl}:").grid(row=i, column=0, padx=10, pady=6, sticky="w")
            ttk.Entry(win, textvariable=var, width=24).grid(row=i, column=1, padx=10, pady=6)

        def submit() -> None:
            try:
                mgr.upsert_mark(sid, subj_v.get(), float(obt_v.get()), float(max_v.get()))
                refresh_all()
                win.destroy()
            except Exception as exc:
                messagebox.showerror("Error", str(exc), parent=win)

        ttk.Button(win, text="Save Mark", command=submit).grid(row=3, column=1, sticky="e", padx=10, pady=10)

    def delete_student_action() -> None:
        sel = tree.selection()
        if not sel:
            return
        if messagebox.askyesno("Confirm", f"Delete student '{sel[0]}' and all marks?"):
            mgr.delete_student(sel[0])
            refresh_all()

    def export_selected() -> None:
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Select Student", "Select a student to export.")
            return
        txt_p, csv_p = mgr.export_report_card(sel[0])
        json_p = mgr.export_class_summary_json()
        messagebox.showinfo("Exported", f"TXT: {txt_p.name}\nCSV: {csv_p.name}\nSummary: {json_p.name}")

    btn_row1 = ttk.Frame(right)
    btn_row1.pack(fill="x", pady=(0, 4))
    ttk.Button(btn_row1, text="Add Student", command=add_student_dialog).pack(side="left", padx=(0, 4))
    ttk.Button(btn_row1, text="Add/Edit Mark", command=add_mark_dialog).pack(side="left", padx=(0, 4))
    ttk.Button(btn_row1, text="Delete", command=delete_student_action).pack(side="right")

    ttk.Button(right, text="Export Report Card (TXT/CSV/JSON)", command=export_selected).pack(fill="x")

    tree.bind("<<TreeviewSelect>>", refresh_marks)
    refresh_all()

    def on_close() -> None:
        mgr.close()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    if "--gui" in sys.argv:
        run_gui()
    else:
        run_cli()