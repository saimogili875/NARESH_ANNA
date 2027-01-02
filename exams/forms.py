from django import forms
from django.forms import inlineformset_factory
from .models import Batch, Chapter, DPP, ExamTemplate, ExamTemplateSection, OnlineExam, Question


class BatchForm(forms.ModelForm):
    class Meta:
        model = Batch
        fields = ['name', 'academic_year']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. JEE Main 2026 - Batch A'}),
            'academic_year': forms.Select(attrs={'class': 'form-select'}),
        }


class ChapterForm(forms.ModelForm):
    class Meta:
        model = Chapter
        fields = ['subject', 'class_year', 'name']
        widgets = {
            'subject': forms.Select(attrs={'class': 'form-select'}),
            'class_year': forms.Select(attrs={'class': 'form-select'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Electrostatics'}),
        }


class QuestionForm(forms.ModelForm):
    option_a = forms.CharField(
        required=False,
        label='Option A',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Option A (supports LaTeX $...$)'}),
    )
    option_b = forms.CharField(
        required=False,
        label='Option B',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Option B'}),
    )
    option_c = forms.CharField(
        required=False,
        label='Option C',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Option C'}),
    )
    option_d = forms.CharField(
        required=False,
        label='Option D',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Option D'}),
    )

    class Meta:
        model = Question
        fields = [
            'chapter',
            'topic',
            'difficulty',
            'question_type',
            'text',
            'image',
            'correct_answer',
            'solution',
            'ideal_seconds',
            'status',
        ]
        widgets = {
            'chapter': forms.Select(attrs={'class': 'form-select'}),
            'topic': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Gauss Law'}),
            'difficulty': forms.Select(attrs={'class': 'form-select'}),
            'question_type': forms.Select(attrs={'class': 'form-select'}),
            'text': forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Question text (supports LaTeX $...$ and $$...$$)'}),
            'image': forms.ClearableFileInput(attrs={'class': 'form-control'}),
            'correct_answer': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'A/B/C/D for single choice, or number for numerical'}),
            'solution': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Step-by-step solution (supports LaTeX)'}),
            'ideal_seconds': forms.NumberInput(attrs={'class': 'form-control', 'min': 10}),
            'status': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and isinstance(self.instance.options, dict):
            self.fields['option_a'].initial = self.instance.options.get('A', '')
            self.fields['option_b'].initial = self.instance.options.get('B', '')
            self.fields['option_c'].initial = self.instance.options.get('C', '')
            self.fields['option_d'].initial = self.instance.options.get('D', '')

    def clean(self):
        cleaned = super().clean()
        qtype = cleaned.get('question_type')
        if qtype == Question.TYPE_SINGLE:
            opts = {
                'A': (cleaned.get('option_a') or '').strip(),
                'B': (cleaned.get('option_b') or '').strip(),
                'C': (cleaned.get('option_c') or '').strip(),
                'D': (cleaned.get('option_d') or '').strip(),
            }
            self.instance.options = opts
        else:
            self.instance.options = {}
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        if obj.question_type == Question.TYPE_SINGLE:
            obj.options = {
                'A': (self.cleaned_data.get('option_a') or '').strip(),
                'B': (self.cleaned_data.get('option_b') or '').strip(),
                'C': (self.cleaned_data.get('option_c') or '').strip(),
                'D': (self.cleaned_data.get('option_d') or '').strip(),
            }
        else:
            obj.options = {}
        if commit:
            obj.save()
        return obj


class QuestionExcelUploadForm(forms.Form):
    file = forms.FileField(
        label='Excel File (.xlsx)',
        widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.xlsx'}),
    )


class DPPForm(forms.ModelForm):
    class Meta:
        model = DPP
        fields = [
            'title',
            'chapter',
            'questions',
            'batches',
            'visible_from',
            'visible_until',
            'is_published',
            'show_solutions',
        ]
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Kinematics DPP #1'}),
            'chapter': forms.Select(attrs={'class': 'form-select'}),
            'questions': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 8}),
            'batches': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 4}),
            'visible_from': forms.DateTimeInput(attrs={'class': 'form-control', 'type': 'datetime-local'}),
            'visible_until': forms.DateTimeInput(attrs={'class': 'form-control', 'type': 'datetime-local'}),
            'is_published': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'show_solutions': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['questions'].queryset = Question.objects.filter(status=Question.STATUS_READY).select_related('chapter__subject')


class ExamTemplateForm(forms.ModelForm):
    class Meta:
        model = ExamTemplate
        fields = ['name', 'duration_minutes', 'description']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. JEE Main / EAMCET / IPE'}),
            'duration_minutes': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }


ExamTemplateSectionFormSet = inlineformset_factory(
    ExamTemplate,
    ExamTemplateSection,
    fields=['subject', 'question_type', 'question_count', 'marks_correct', 'marks_wrong', 'order'],
    extra=2,
    can_delete=True,
    widgets={
        'subject': forms.Select(attrs={'class': 'form-select form-select-sm'}),
        'question_type': forms.Select(attrs={'class': 'form-select form-select-sm'}),
        'question_count': forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'min': 1}),
        'marks_correct': forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'step': '0.25'}),
        'marks_wrong': forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'step': '0.25'}),
        'order': forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'min': 0}),
    },
)


class OnlineExamForm(forms.ModelForm):
    class Meta:
        model = OnlineExam
        fields = [
            'title',
            'exam_type',
            'category',
            'template',
            'batches',
            'window_start',
            'window_end',
            'duration_minutes',
            'late_entry_minutes',
            'shuffle_questions',
            'shuffle_options',
            'result_released',
            'linked_marks_exam',
        ]
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. JEE Main Grand Test 1'}),
            'exam_type': forms.Select(attrs={'class': 'form-select'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'template': forms.Select(attrs={'class': 'form-select'}),
            'batches': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 4}),
            'window_start': forms.DateTimeInput(attrs={'class': 'form-control', 'type': 'datetime-local'}),
            'window_end': forms.DateTimeInput(attrs={'class': 'form-control', 'type': 'datetime-local'}),
            'duration_minutes': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'late_entry_minutes': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'shuffle_questions': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'shuffle_options': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'result_released': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'linked_marks_exam': forms.Select(attrs={'class': 'form-select'}),
        }
