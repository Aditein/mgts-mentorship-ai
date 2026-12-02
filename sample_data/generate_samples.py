"""Run with python sample_data/generate_samples.py (from any directory)."""
import sys
from pathlib import Path
from datetime import datetime
from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

OUT = Path(__file__).resolve().parent
sys.path.insert(0,str(OUT.parent))
from backend.seed_data import generate_seed

HEADERS = ['ID пары','ID наставника','Отдел','Месяц','Общая оценка','Комментарий','Оценка задач',
           'Обратная связь','Оценка команды','Дата отправки','Дата открытия']
MESSY = {0:'Ключ связки',1:'Шифр куратора',3:'Волна опроса',4:'Сводный балл',5:'Что изменилось'}

QUESTIONS = {
    'Анкета стажёра': [
        'Как вы оцениваете месяц стажировки в целом по шкале от 1 до 5?',
        'Насколько интересны задачи и соответствует ли их сложность вашему опыту?',
        'Как вы оцениваете обратную связь от наставника?',
        'Насколько комфортно работать с командой?',
        'Какой результат удалось получить в этом месяце и что помешало?',
        'Что стоит изменить в следующем месяце и хотите ли вы продолжить работу в команде?'],
    'Анкета наставника': [
        'Как вы оцениваете прогресс стажёра за месяц по шкале от 1 до 5?',
        'Как стажёр справляется со сложностью задач?',
        'Как регулярно вы разбираете результаты вместе?',
        'Как стажёр взаимодействует с командой?',
        'Какую задачу стажёр выполнил самостоятельно и чем это подтверждается?',
        'Какую поддержку или новую зону ответственности вы предложите на следующий месяц?']
}


def write_book(pairs,side,messy):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Ежемесячная анкета'
    ws.append(list(MESSY.values()) if messy else HEADERS)
    for p in pairs:
        for k,m in enumerate(p['months']):
            entry = m[side]
            aspects = entry.get('subscores') or dict(tasks=4,feedback=4,team=5)
            submitted = entry.get('submitted_at') or f'2026-{k+5:02}-21T15:30:00'
            opened = entry.get('survey_open_at') or f'2026-{k+5:02}-17T09:00:00'
            comment = entry['t']
            if p['id']=='ST-05' and side=='i' and k>=4:
                comment = ['Второй месяц переношу одни и те же таблички. Хочу попробовать исследование.',
                           'Всё супер, просто я перерос эти задачи. Третий месяц те же выгрузки.'][k-4]
                aspects = dict(tasks=2,feedback=4.5,team=5)
            row = [p['id'],p['mentorId'],p['dept'],m['month_label'],entry['s'],comment,
                   aspects['tasks'],aspects['feedback'],aspects['team'],datetime.fromisoformat(submitted),
                   datetime.fromisoformat(opened)]
            ws.append([row[i] for i in MESSY] if messy else row)
    for cell in ws[1]:
        cell.font = Font(bold=True,color='FFFFFF')
        cell.fill = PatternFill('solid',fgColor='16445A')
    for i,column in enumerate(ws.columns,1):
        ws.column_dimensions[get_column_letter(i)].width = min(78,max(len(str(c.value or '')) for c in column)+3)
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    name = 'interns' if side=='i' else 'mentors'
    wb.save(OUT/(f'messy_{name}.xlsx' if messy else f'{name}_mock.xlsx'))


def write_edge_books():
    periods = [datetime(2026+(n<=2),n,1) for n in (9,10,11,12,1,2)]
    for side in ('interns','mentors'):
        book = Workbook()
        book.active.title = 'Инструкция'
        book.active.append(['Учебная выгрузка. Каждый лист содержит один отчётный месяц.'])
        # The tab order intentionally differs from chronological order.
        for k in (2,1,0,5,4,3):
            sheet = book.create_sheet(periods[k].strftime('%Y-%m'))
            sheet.append(['ID пары','Общая оценка','Комментарий'])
            sheet.append(['ST-02',4.5,'Подготовили отчёт по обращениям.'])
            sheet.freeze_panes = 'A2'
        book.save(OUT/f'sept_start_{side}.xlsx')
        book.close()

        book = Workbook()
        sheet = book.active
        sheet.title = 'Анкеты'
        sheet.append(['ID пары','Отчётный месяц','Насколько интересны задачи (1–10)?',
                      'Оцените обратную связь 1–10','Что бы вы улучшили?','С какими трудностями столкнулись?'])
        for k,d in enumerate(periods):
            scores = (1+k,10-k) if side=='interns' else (10-k,6+k%4)
            sheet.append(['ST-02',d,*scores,'Планирование задач.','Долго ждали доступ к отчёту.'])
            sheet.cell(sheet.max_row,2).number_format = 'yyyy-mm'
        sheet.freeze_panes = 'C2'
        sheet.auto_filter.ref = sheet.dimensions
        for k,width in enumerate((14,20,40,34,30,42),1):
            sheet.column_dimensions[get_column_letter(k)].width = width
        book.save(OUT/f'scale10_questions_{side}.xlsx')
        book.close()


def main():
    pairs = generate_seed()[:5]
    write_edge_books()
    for side in ('i','m'):
        for messy in (False,True):
            write_book(pairs,side,messy)
    doc = Document()
    doc.add_heading('МГТС · Ежемесячная обратная связь',0)
    doc.add_paragraph('Тренировочная форма. Для связи ответов используйте код пары и отчётный месяц.')
    for title,questions in QUESTIONS.items():
        doc.add_heading(title,1)
        for q in questions:
            doc.add_paragraph(q,style='List Number')
    doc.save(OUT/'surveys_structure.docx')


if __name__=='__main__':
    main()

