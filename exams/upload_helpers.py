import base64
import hashlib
import io
import json
import re
import uuid
import zipfile
from PIL import Image

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

MAX_ZIP_BYTES = 20 * 1024 * 1024
MAX_IMAGE_BYTES = 2 * 1024 * 1024
ZIP_IMG_RE = re.compile(r'^q(\d+)\.(png|jpe?g)$', re.IGNORECASE)


def _norm_text(val):
    return (val or '').strip()


def _norm_options(opts):
    if not isinstance(opts, dict):
        return ()
    return tuple(sorted((str(k).strip().upper(), str(v).strip()) for k, v in opts.items()))


def _hash_bytes(data):
    return hashlib.sha256(data or b'').hexdigest()


def _read_field_bytes(file_field):
    if not file_field or not file_field.name:
        return b''
    try:
        with file_field.open('rb') as fh:
            return fh.read()
    except (FileNotFoundError, OSError):
        return b''


def parse_and_validate_zip(zip_upload):
    """Read zip in memory (no extractall), verify images with Pillow, enforce size limits."""
    images_by_qnum = {}
    errors = []
    if not zip_upload:
        return images_by_qnum, errors

    if getattr(zip_upload, 'size', 0) > MAX_ZIP_BYTES:
        errors.append('ZIP file exceeds the 20 MB limit.')
        return images_by_qnum, errors

    raw_bytes = zip_upload.read()
    if len(raw_bytes) > MAX_ZIP_BYTES:
        errors.append('ZIP file exceeds the 20 MB limit.')
        return images_by_qnum, errors

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile:
        errors.append('Uploaded images file is not a valid ZIP archive.')
        return images_by_qnum, errors

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            base = name.rsplit('/', 1)[-1]
            if name.startswith('__MACOSX/') or base.startswith('._') or not base:
                continue

            m = ZIP_IMG_RE.match(base)
            if not m:
                errors.append(f'Invalid file "{base}" in ZIP. Only Q<n>.png/.jpg/.jpeg images are allowed.')
                continue

            qnum = int(m.group(1))
            if qnum < 1:
                errors.append(f'Invalid question number in "{base}".')
                continue
            if qnum in images_by_qnum:
                errors.append(f'Duplicate image for question #{qnum} ("{base}").')
                continue

            if info.file_size > MAX_IMAGE_BYTES:
                errors.append(f'Image "{base}" exceeds the 2 MB limit.')
                continue

            img_bytes = zf.read(info.filename)
            if len(img_bytes) > MAX_IMAGE_BYTES:
                errors.append(f'Image "{base}" exceeds the 2 MB limit.')
                continue

            try:
                with Image.open(io.BytesIO(img_bytes)) as im:
                    im.verify()
            except Exception:
                errors.append(f'Image "{base}" is corrupted or not a valid image.')
                continue

            ext = m.group(2).lower()
            mime = 'image/png' if ext == 'png' else 'image/jpeg'
            images_by_qnum[qnum] = {
                'filename': base,
                'bytes': img_bytes,
                'hash': _hash_bytes(img_bytes),
                'mime': mime,
            }

    return images_by_qnum, errors


def build_upload_preview(exam, valid_rows, preview_rows, images_by_qnum, zip_errors):
    """Validate section counts, image matching, duplicates; return full preview context."""
    sections = list(exam.template.sections.select_related('subject').all())
    sections_by_key = {(s.subject_id, s.question_type): s for s in sections}

    existing_eqs = list(exam.exam_questions.select_related('question__chapter__subject'))
    existing_counts = {}
    existing_sigs = set()
    for eq in existing_eqs:
        q = eq.question
        key = (q.chapter.subject_id, q.question_type)
        existing_counts[key] = existing_counts.get(key, 0) + 1
        img_hash = _hash_bytes(_read_field_bytes(q.image))
        existing_sigs.add((_norm_text(q.text), _norm_options(q.options), img_hash))

    # Filter out header-only/empty-sheet synthetic error rows vs actual data rows
    data_rows = [r for r in preview_rows if 'subject_id' in r]
    global_errors = list(zip_errors)
    if not data_rows and preview_rows:
        for r in preview_rows:
            global_errors.extend(r.get('errors', []))
    elif not data_rows:
        global_errors.append('No question rows found in the Excel file.')

    # Unmatched images check
    total_data_rows = len(data_rows)
    for qnum, img_info in sorted(images_by_qnum.items()):
        if qnum < 1 or qnum > total_data_rows:
            global_errors.append(
                f'Image "{img_info["filename"]}" (question #{qnum}) does not match any data row (found {total_data_rows} row(s)).'
            )

    incoming_counts = {}
    seen_batch_sigs = set()
    for idx, row in enumerate(data_rows, start=1):
        row['q_index'] = idx
        img_info = images_by_qnum.get(idx)
        if img_info:
            row['image_name'] = img_info['filename']
            row['image_hash'] = img_info['hash']
            row['image_thumb'] = f"data:{img_info['mime']};base64,{base64.b64encode(img_info['bytes']).decode('ascii')}"
        else:
            row['image_name'] = ''
            row['image_hash'] = _hash_bytes(b'')
            row['image_thumb'] = ''

        sec_key = (row.get('subject_id'), row.get('question_type'))
        if row.get('subject_id') and sec_key not in sections_by_key:
            row['errors'].append(
                f'Subject "{row.get("subject_name")}" ({row.get("question_type")}) is not in this exam\'s template.'
            )
        elif row.get('subject_id'):
            incoming_counts[sec_key] = incoming_counts.get(sec_key, 0) + 1

        sig = (_norm_text(row.get('text')), _norm_options(row.get('options')), row['image_hash'])
        if sig in existing_sigs:
            row['errors'].append('Duplicate question: text, options, and image already exist in this exam.')
        elif sig in seen_batch_sigs:
            row['errors'].append('Duplicate question within this Excel upload.')
        else:
            seen_batch_sigs.add(sig)

    section_summary = []
    for sec in sections:
        key = (sec.subject_id, sec.question_type)
        ex_c = existing_counts.get(key, 0)
        in_c = incoming_counts.get(key, 0)
        tot_c = ex_c + in_c
        exceeds = tot_c > sec.question_count
        if exceeds:
            global_errors.append(
                f'{sec.subject.name} ({sec.get_question_type_display()}): total would be {tot_c}, exceeding template limit {sec.question_count}.'
            )
        section_summary.append({
            'subject': sec.subject.name,
            'question_type': sec.get_question_type_display(),
            'existing': ex_c,
            'incoming': in_c,
            'total': tot_c,
            'limit': sec.question_count,
            'exceeds': exceeds,
        })

    row_error_count = sum(1 for r in data_rows if r.get('errors'))
    has_errors = bool(global_errors or row_error_count or not data_rows)

    return {
        'data_rows': data_rows,
        'section_summary': section_summary,
        'global_errors': global_errors,
        'has_errors': has_errors,
    }


def save_temp_upload_to_storage(exam_id, user_id, data_rows, images_by_qnum):
    """Store temporary manifest and images in default_storage (not session). Return upload_token."""
    token = uuid.uuid4().hex
    prefix = f'tmp_exam_uploads/{exam_id}/{token}'
    img_paths = {}
    for qnum, img_info in images_by_qnum.items():
        rel_path = f'{prefix}/{img_info["filename"]}'
        saved_path = default_storage.save(rel_path, ContentFile(img_info['bytes']))
        img_paths[str(qnum)] = {'path': saved_path, 'filename': img_info['filename']}

    serializable_rows = []
    for r in data_rows:
        serializable_rows.append({
            'q_index': r['q_index'],
            'subject_id': r['subject_id'],
            'class_year': r['class_year'],
            'chapter_name': r['chapter_name'],
            'topic': r['topic'],
            'difficulty': r['difficulty'],
            'question_type': r['question_type'],
            'text': r['text'],
            'options': r['options'],
            'correct_answer': r['correct_answer'],
            'solution': r['solution'],
            'ideal_seconds': r['ideal_seconds'],
            'status': r['status'],
        })

    manifest = {
        'exam_id': exam_id,
        'user_id': user_id,
        'rows': serializable_rows,
        'images': img_paths,
    }
    manifest_path = f'{prefix}/manifest.json'
    default_storage.save(manifest_path, ContentFile(json.dumps(manifest).encode('utf-8')))
    return token


def load_temp_upload_from_storage(exam_id, user_id, token):
    if not token or not re.match(r'^[0-9a-f]{32}$', token):
        return None
    manifest_path = f'tmp_exam_uploads/{exam_id}/{token}/manifest.json'
    if not default_storage.exists(manifest_path):
        return None
    with default_storage.open(manifest_path, 'rb') as fh:
        manifest = json.loads(fh.read().decode('utf-8'))
    if manifest.get('exam_id') != exam_id or manifest.get('user_id') != user_id:
        return None
    return manifest


def delete_temp_upload_from_storage(exam_id, token):
    if not token or not re.match(r'^[0-9a-f]{32}$', token):
        return
    prefix = f'tmp_exam_uploads/{exam_id}/{token}'
    manifest_path = f'{prefix}/manifest.json'
    if default_storage.exists(manifest_path):
        try:
            with default_storage.open(manifest_path, 'rb') as fh:
                manifest = json.loads(fh.read().decode('utf-8'))
            for img_meta in manifest.get('images', {}).values():
                p = img_meta.get('path')
                if p and default_storage.exists(p):
                    default_storage.delete(p)
        except Exception:
            pass
        default_storage.delete(manifest_path)
