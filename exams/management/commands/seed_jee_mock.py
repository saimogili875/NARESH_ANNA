from datetime import timedelta
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import AcademicYear
from exams.models import Batch, Chapter, OnlineExam, OnlineExamQuestion, Question
from exams.presets import ensure_jee_main_preset
from marks.models import Subject
from students.models import Student


# 75 verified JEE Main questions:
# - Maths: 20 single + 5 numerical
# - Physics: 20 single + 5 numerical
# - Chemistry: 20 single + 5 numerical

JEE_MOCK_QUESTIONS = [
    # ==================== MATHS: 20 SINGLE CHOICE ====================
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Quadratic Equations', 'topic': 'Roots & Coefficients',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'If $\\alpha$ and $\\beta$ are the roots of $x^2 - 5x + 6 = 0$, then the value of $\\alpha^2 + \\beta^2$ is:',
        'options': {'A': '13', 'B': '19', 'C': '25', 'D': '37'},
        'answer': 'A',
        'solution': '$\\alpha + \\beta = 5$ and $\\alpha\\beta = 6$. Thus $\\alpha^2 + \\beta^2 = (\\alpha + \\beta)^2 - 2\\alpha\\beta = 25 - 12 = 13$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Complex Numbers', 'topic': 'Modulus & Argument',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The modulus of the complex number $z = \\frac{1 + i}{1 - i}$ is:',
        'options': {'A': '0', 'B': '1', 'C': '$\\sqrt{2}$', 'D': '2'},
        'answer': 'B',
        'solution': '$|z| = \\frac{|1+i|}{|1-i|} = \\frac{\\sqrt{2}}{\\sqrt{2}} = 1$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Sequences and Series', 'topic': 'AP & GP',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The sum of the infinite geometric series $1 + \\frac{1}{3} + \\frac{1}{9} + \\frac{1}{27} + \\dots$ is:',
        'options': {'A': '$\\frac{2}{3}$', 'B': '$\\frac{3}{2}$', 'C': '$\\frac{4}{3}$', 'D': '2'},
        'answer': 'B',
        'solution': 'First term $a = 1$, common ratio $r = \\frac{1}{3}$. Sum $S_\\infty = \\frac{a}{1-r} = \\frac{1}{1 - 1/3} = \\frac{3}{2}$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Permutations and Combinations', 'topic': 'Combinations',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'If $^nC_8 = ^nC_2$, then the value of $^nC_2$ is:',
        'options': {'A': '10', 'B': '45', 'C': '90', 'D': '55'},
        'answer': 'B',
        'solution': '$^nC_8 = ^nC_2 \\implies n = 8 + 2 = 10$. Therefore $^{10}C_2 = \\frac{10 \\times 9}{2} = 45$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Binomial Theorem', 'topic': 'General Term',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The term independent of $x$ in the expansion of $\\left(x + \\frac{1}{x}\\right)^6$ is:',
        'options': {'A': '10', 'B': '15', 'C': '20', 'D': '6'},
        'answer': 'C',
        'solution': 'General term $T_{r+1} = ^6C_r x^{6-2r}$. For independent term, $6 - 2r = 0 \\implies r = 3$, so $^6C_3 = 20$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Straight Lines', 'topic': 'Distance & Slope',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The perpendicular distance of the point $(3, 4)$ from the line $3x + 4y - 5 = 0$ is:',
        'options': {'A': '2', 'B': '4', 'C': '5', 'D': '20'},
        'answer': 'B',
        'solution': '$d = \\frac{|3(3) + 4(4) - 5|}{\\sqrt{3^2 + 4^2}} = \\frac{|9 + 16 - 5|}{5} = \\frac{20}{5} = 4$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Circles', 'topic': 'Center and Radius',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The radius of the circle $x^2 + y^2 - 6x + 8y - 11 = 0$ is:',
        'options': {'A': '4', 'B': '5', 'C': '6', 'D': '36'},
        'answer': 'C',
        'solution': 'Here $g = -3, f = 4, c = -11$. Radius $r = \\sqrt{g^2 + f^2 - c} = \\sqrt{9 + 16 + 11} = \\sqrt{36} = 6$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Conic Sections', 'topic': 'Parabola',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The length of the latus rectum of the parabola $y^2 = 12x$ is:',
        'options': {'A': '3', 'B': '6', 'C': '12', 'D': '24'},
        'answer': 'C',
        'solution': 'Comparing with $y^2 = 4ax$, we get $4a = 12$. The length of the latus rectum is $4a = 12$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Trigonometric Functions', 'topic': 'Identities',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The value of $\\sin 15^\\circ$ is:',
        'options': {'A': '$\\frac{\\sqrt{3}-1}{2\\sqrt{2}}$', 'B': '$\\frac{\\sqrt{3}+1}{2\\sqrt{2}}$', 'C': '$\\frac{\\sqrt{3}-1}{2}$', 'D': '$\\frac{1}{2\\sqrt{2}}$'},
        'answer': 'A',
        'solution': '$\\sin(45^\\circ - 30^\\circ) = \\sin 45^\\circ\\cos 30^\\circ - \\cos 45^\\circ\\sin 30^\\circ = \\frac{\\sqrt{3}-1}{2\\sqrt{2}}$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Limits and Continuity', 'topic': 'Standard Limits',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The value of $\\lim_{x \\to 0} \\frac{\\sin 5x}{x}$ is:',
        'options': {'A': '0', 'B': '1', 'C': '5', 'D': '$\\frac{1}{5}$'},
        'answer': 'C',
        'solution': '$\\lim_{x \\to 0} 5 \\cdot \\frac{\\sin 5x}{5x} = 5 \\times 1 = 5$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Matrices and Determinants', 'topic': 'Determinants',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'If $A = \\begin{pmatrix} 2 & 3 \\\\ 1 & 4 \\end{pmatrix}$, then $\\det(2A)$ is equal to:',
        'options': {'A': '5', 'B': '10', 'C': '20', 'D': '40'},
        'answer': 'C',
        'solution': '$\\det(A) = 8 - 3 = 5$. For a $2 \\times 2$ matrix, $\\det(2A) = 2^2 \\det(A) = 4 \\times 5 = 20$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Differentiation', 'topic': 'Derivatives',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'If $y = e^{2x} \\sin x$, then $\\frac{dy}{dx}$ at $x = 0$ is:',
        'options': {'A': '0', 'B': '1', 'C': '2', 'D': '3'},
        'answer': 'B',
        'solution': "$y' = 2e^{2x}\\sin x + e^{2x}\\cos x$. At $x = 0$, $y'(0) = 0 + 1 \\cdot 1 = 1$.",
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Applications of Derivatives', 'topic': 'Maxima and Minima',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The minimum value of $f(x) = x^2 - 4x + 7$ for $x \\in \\mathbb{R}$ is:',
        'options': {'A': '2', 'B': '3', 'C': '4', 'D': '7'},
        'answer': 'B',
        'solution': '$f(x) = (x - 2)^2 + 3 \\ge 3$, achieved at $x = 2$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Indefinite Integration', 'topic': 'Standard Integrals',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The integral $\\int \\frac{1}{1 + x^2} \\, dx$ is:',
        'options': {'A': '$\\sin^{-1} x + C$', 'B': '$\\tan^{-1} x + C$', 'C': '$\\ln(1 + x^2) + C$', 'D': '$\\sec^{-1} x + C$'},
        'answer': 'B',
        'solution': 'Standard integral: $\\int \\frac{dx}{1 + x^2} = \\tan^{-1} x + C$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Definite Integration', 'topic': 'Properties of Definite Integrals',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The value of $\\int_{0}^{\\pi/2} \\frac{\\sin x}{\\sin x + \\cos x} \\, dx$ is:',
        'options': {'A': '$\\frac{\\pi}{2}$', 'B': '$\\frac{\\pi}{4}$', 'C': '$\\pi$', 'D': '0'},
        'answer': 'B',
        'solution': 'Using $I = \\int_0^a f(a-x)\\,dx$, $2I = \\int_0^{\\pi/2} 1\\,dx = \\frac{\\pi}{2} \\implies I = \\frac{\\pi}{4}$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Differential Equations', 'topic': 'Order & Degree',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The solution of $\\frac{dy}{dx} = \\frac{y}{x}$ passing through $(1, 2)$ is:',
        'options': {'A': '$y = 2x$', 'B': '$y = x + 1$', 'C': '$y = 2/x$', 'D': '$y = x^2 + 1$'},
        'answer': 'A',
        'solution': 'Separating variables: $\\frac{dy}{y} = \\frac{dx}{x} \\implies y = Cx$. At $(1, 2)$, $C = 2 \\implies y = 2x$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Vector Algebra', 'topic': 'Dot Product',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'If $\\vec{a} = 2\\hat{i} + \\hat{j} - 2\\hat{k}$ and $\\vec{b} = \\hat{i} + 2\\hat{j} + 2\\hat{k}$, then $\\vec{a} \\cdot \\vec{b}$ is:',
        'options': {'A': '0', 'B': '2', 'C': '4', 'D': '8'},
        'answer': 'A',
        'solution': '$\\vec{a} \\cdot \\vec{b} = 2(1) + 1(2) + (-2)(2) = 2 + 2 - 4 = 0$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Three Dimensional Geometry', 'topic': 'Direction Cosines',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'If a line makes angles $60^\\circ, 60^\\circ, \\theta$ with the positive $x, y, z$ axes respectively, then $\\cos^2 \\theta$ is:',
        'options': {'A': '$\\frac{1}{4}$', 'B': '$\\frac{1}{2}$', 'C': '$\\frac{3}{4}$', 'D': '1'},
        'answer': 'B',
        'solution': '$\\cos^2 60^\\circ + \\cos^2 60^\\circ + \\cos^2 \\theta = 1 \\implies \\frac{1}{4} + \\frac{1}{4} + \\cos^2\\theta = 1 \\implies \\cos^2\\theta = \\frac{1}{2}$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Probability', 'topic': 'Conditional Probability',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'Two dice are thrown simultaneously. The probability of getting a sum of 8 is:',
        'options': {'A': '$\\frac{1}{6}$', 'B': '$\\frac{5}{36}$', 'C': '$\\frac{1}{9}$', 'D': '$\\frac{7}{36}$'},
        'answer': 'B',
        'solution': 'Favourable outcomes: $(2,6),(3,5),(4,4),(5,3),(6,2)$ — 5 out of 36. Probability $= \\frac{5}{36}$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Relations and Functions', 'topic': 'Inverse Functions',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'If $f(x) = 3x - 4$ for $x \\in \\mathbb{R}$, then $f^{-1}(5)$ is:',
        'options': {'A': '1', 'B': '2', 'C': '3', 'D': '11'},
        'answer': 'C',
        'solution': 'Let $3x - 4 = 5 \\implies 3x = 9 \\implies x = 3$. Hence $f^{-1}(5) = 3$.',
    },

    # ==================== MATHS: 5 NUMERICAL ====================
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Quadratic Equations', 'topic': 'Discriminant',
        'difficulty': 'medium', 'type': 'numerical', 'ideal': 120,
        'text': 'If the equation $x^2 - kx + 9 = 0$ has equal real roots and $k > 0$, find the value of $k$.',
        'options': {},
        'answer': '6',
        'solution': 'For equal roots, $D = k^2 - 4(1)(9) = 0 \\implies k^2 = 36 \\implies k = 6$ (since $k > 0$).',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Matrices and Determinants', 'topic': 'Trace & Determinant',
        'difficulty': 'medium', 'type': 'numerical', 'ideal': 120,
        'text': 'Find the determinant of the matrix $\\begin{pmatrix} 5 & 2 \\\\ 3 & 4 \\end{pmatrix}$.',
        'options': {},
        'answer': '14',
        'solution': '$\\det = 5 \\times 4 - 2 \\times 3 = 20 - 6 = 14$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Definite Integration', 'topic': 'Area Under Curve',
        'difficulty': 'medium', 'type': 'numerical', 'ideal': 120,
        'text': 'Evaluate $\\int_{0}^{3} (2x + 1) \\, dx$.',
        'options': {},
        'answer': '12',
        'solution': '$[x^2 + x]_0^3 = (9 + 3) - 0 = 12$.',
    },
    {
        'subject': 'Maths', 'year': '1', 'chapter': 'Permutations and Combinations', 'topic': 'Arrangements',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'In how many ways can 4 distinct books be arranged on a shelf?',
        'options': {},
        'answer': '24',
        'solution': 'Number of permutations $= 4! = 4 \\times 3 \\times 2 \\times 1 = 24$.',
    },
    {
        'subject': 'Maths', 'year': '2', 'chapter': 'Vector Algebra', 'topic': 'Magnitude',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'Find the magnitude of the vector $\\vec{v} = 3\\hat{i} + 4\\hat{j} + 12\\hat{k}$.',
        'options': {},
        'answer': '13',
        'solution': '$|\\vec{v}| = \\sqrt{3^2 + 4^2 + 12^2} = \\sqrt{9 + 16 + 144} = \\sqrt{169} = 13$.',
    },

    # ==================== PHYSICS: 20 SINGLE CHOICE ====================
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Units and Dimensions', 'topic': 'Dimensional Analysis',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The dimensional formula for Planck’s constant $h$ is:',
        'options': {'A': '$[ML^2T^{-1}]$', 'B': '$[ML^2T^{-2}]$', 'C': '$[MLT^{-1}]$', 'D': '$[ML^2T^{-3}]$'},
        'answer': 'A',
        'solution': '$E = h\\nu \\implies [h] = \\frac{[E]}{[\\nu]} = \\frac{[ML^2T^{-2}]}{[T^{-1}]} = [ML^2T^{-1}]$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Kinematics', 'topic': 'Projectile Motion',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'A ball is projected vertically upward with velocity $20\\text{ m/s}$. Taking $g = 10\\text{ m/s}^2$, the maximum height reached is:',
        'options': {'A': '10 m', 'B': '20 m', 'C': '30 m', 'D': '40 m'},
        'answer': 'B',
        'solution': '$H = \\frac{u^2}{2g} = \\frac{20^2}{2 \\times 10} = \\frac{400}{20} = 20\\text{ m}$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Laws of Motion', 'topic': 'Newton Second Law',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'A block of mass $5\\text{ kg}$ is acted upon by a net horizontal force of $15\\text{ N}$. Its acceleration is:',
        'options': {'A': '$2\\text{ m/s}^2$', 'B': '$3\\text{ m/s}^2$', 'C': '$5\\text{ m/s}^2$', 'D': '$75\\text{ m/s}^2$'},
        'answer': 'B',
        'solution': '$a = \\frac{F}{m} = \\frac{15}{5} = 3\\text{ m/s}^2$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Work, Energy and Power', 'topic': 'Kinetic Energy',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'If the linear momentum of a body is doubled, its kinetic energy increases by a factor of:',
        'options': {'A': '2', 'B': '3', 'C': '4', 'D': '8'},
        'answer': 'C',
        'solution': '$K = \\frac{p^2}{2m}$. When $p \\to 2p$, $K \\to 4K$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Rotational Motion', 'topic': 'Moment of Inertia',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The moment of inertia of a solid sphere of mass $M$ and radius $R$ about its diameter is:',
        'options': {'A': '$\\frac{2}{5}MR^2$', 'B': '$\\frac{2}{3}MR^2$', 'C': '$\\frac{1}{2}MR^2$', 'D': '$MR^2$'},
        'answer': 'A',
        'solution': 'Standard result: $I = \\frac{2}{5}MR^2$ for a solid sphere about any diameter.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Gravitation', 'topic': 'Escape Velocity',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The ratio of escape velocity to orbital velocity just above the Earth’s surface is:',
        'options': {'A': '1 : 1', 'B': '$\\sqrt{2}$ : 1', 'C': '2 : 1', 'D': '1 : $\\sqrt{2}$'},
        'answer': 'B',
        'solution': '$v_e = \\sqrt{2gR}$ and $v_o = \\sqrt{gR}$, so $\\frac{v_e}{v_o} = \\sqrt{2}$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Thermodynamics', 'topic': 'First Law',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'In an isothermal process of an ideal gas, which quantity remains constant?',
        'options': {'A': 'Pressure', 'B': 'Volume', 'C': 'Internal energy', 'D': 'Entropy'},
        'answer': 'C',
        'solution': 'For an ideal gas, internal energy $U$ depends only on temperature $T$. In an isothermal process $T$ is constant, so $\\Delta U = 0$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Simple Harmonic Motion', 'topic': 'Time Period',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'If the length of a simple pendulum is made 4 times, its time period becomes:',
        'options': {'A': 'Half', 'B': 'Double', 'C': '4 times', 'D': 'Unchanged'},
        'answer': 'B',
        'solution': '$T = 2\\pi\\sqrt{\\frac{L}{g}} \\propto \\sqrt{L}$. Thus $L \\to 4L \\implies T \\to 2T$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Waves', 'topic': 'Wave Speed',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'A wave of frequency $500\\text{ Hz}$ has a wavelength of $0.68\\text{ m}$. Its speed is:',
        'options': {'A': '$170\\text{ m/s}$', 'B': '$340\\text{ m/s}$', 'C': '$680\\text{ m/s}$', 'D': '$735\\text{ m/s}$'},
        'answer': 'B',
        'solution': '$v = f\\lambda = 500 \\times 0.68 = 340\\text{ m/s}$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Properties of Matter', 'topic': 'Bernoulli Principle',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'Bernoulli’s theorem is a consequence of conservation of:',
        'options': {'A': 'Mass', 'B': 'Linear momentum', 'C': 'Energy', 'D': 'Angular momentum'},
        'answer': 'C',
        'solution': 'Bernoulli’s equation expresses conservation of mechanical energy per unit volume for steady, incompressible, non-viscous flow.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Electrostatics', 'topic': 'Coulomb Law & Gauss Law',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'A charge $q$ is placed at the centre of a cube of side $a$. The electric flux through one face of the cube is:',
        'options': {'A': '$\\frac{q}{\\varepsilon_0}$', 'B': '$\\frac{q}{6\\varepsilon_0}$', 'C': '$\\frac{q}{4\\varepsilon_0}$', 'D': '$\\frac{6q}{\\varepsilon_0}$'},
        'answer': 'B',
        'solution': 'Total flux through 6 symmetric faces is $\\frac{q}{\\varepsilon_0}$. Flux through one face is $\\frac{q}{6\\varepsilon_0}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Capacitance', 'topic': 'Energy Stored',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'A $4\\,\\mu\\text{F}$ capacitor is charged to $100\\text{ V}$. The electrostatic energy stored in it is:',
        'options': {'A': '0.01 J', 'B': '0.02 J', 'C': '0.04 J', 'D': '0.2 J'},
        'answer': 'B',
        'solution': '$U = \\frac{1}{2}CV^2 = \\frac{1}{2}(4 \\times 10^{-6})(100)^2 = 2 \\times 10^{-2}\\text{ J} = 0.02\\text{ J}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Current Electricity', 'topic': 'Resistors',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'Two resistors of $6\\,\\Omega$ and $3\\,\\Omega$ are connected in parallel. Their equivalent resistance is:',
        'options': {'A': '$2\\,\\Omega$', 'B': '$4.5\\,\\Omega$', 'C': '$9\\,\\Omega$', 'D': '$18\\,\\Omega$'},
        'answer': 'A',
        'solution': '$R_{\\text{eq}} = \\frac{6 \\times 3}{6 + 3} = \\frac{18}{9} = 2\\,\\Omega$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Moving Charges and Magnetism', 'topic': 'Lorentz Force',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'A charged particle enters a uniform magnetic field perpendicular to the field. Its kinetic energy:',
        'options': {'A': 'Increases', 'B': 'Decreases', 'C': 'Remains constant', 'D': 'Becomes zero'},
        'answer': 'C',
        'solution': 'Magnetic force $\\vec{F} = q(\\vec{v} \\times \\vec{B})$ is always perpendicular to $\\vec{v}$, so it does zero work and kinetic energy stays constant.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Electromagnetic Induction', 'topic': 'Faraday Law',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'Lenz’s law is a direct consequence of the law of conservation of:',
        'options': {'A': 'Charge', 'B': 'Momentum', 'C': 'Energy', 'D': 'Mass'},
        'answer': 'C',
        'solution': 'Lenz’s law opposes the cause producing the induced EMF, which ensures mechanical work is converted into electrical energy (conservation of energy).',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Alternating Current', 'topic': 'RMS Value',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'If the peak value of an AC current is $10\\sqrt{2}\\text{ A}$, its RMS value is:',
        'options': {'A': '$5\\text{ A}$', 'B': '$10\\text{ A}$', 'C': '$10\\sqrt{2}\\text{ A}$', 'D': '$20\\text{ A}$'},
        'answer': 'B',
        'solution': '$I_{\\text{rms}} = \\frac{I_0}{\\sqrt{2}} = \\frac{10\\sqrt{2}}{\\sqrt{2}} = 10\\text{ A}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Ray Optics', 'topic': 'Lens Formula',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The focal length of a convex lens of power $+2.5\\text{ D}$ is:',
        'options': {'A': '25 cm', 'B': '40 cm', 'C': '50 cm', 'D': '250 cm'},
        'answer': 'B',
        'solution': '$f = \\frac{1}{P} = \\frac{1}{2.5}\\text{ m} = 0.4\\text{ m} = 40\\text{ cm}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Wave Optics', 'topic': 'YDSE',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'In Young’s double-slit experiment, if the slit separation is halved and screen distance is doubled, the fringe width becomes:',
        'options': {'A': 'Unchanged', 'B': 'Doubled', 'C': '4 times', 'D': 'One-fourth'},
        'answer': 'C',
        'solution': '$\\beta = \\frac{\\lambda D}{d}$. With $D \\to 2D$ and $d \\to d/2$, $\\beta \\to 4\\beta$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Dual Nature of Radiation', 'topic': 'Photoelectric Effect',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The de Broglie wavelength of an electron accelerated through a potential difference of $100\\text{ V}$ is approximately:',
        'options': {'A': '$0.123\\text{ nm}$', 'B': '$1.23\\text{ nm}$', 'C': '$12.3\\text{ nm}$', 'D': '$0.012\\text{ nm}$'},
        'answer': 'A',
        'solution': '$\\lambda \\approx \\frac{12.27}{\\sqrt{V}}\\,\\text{\\AA} = \\frac{12.27}{10}\\,\\text{\\AA} \\approx 1.23\\,\\text{\\AA} = 0.123\\text{ nm}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Semiconductors', 'topic': 'Logic Gates',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'Which logic gate produces output $1$ only when all of its inputs are $1$?',
        'options': {'A': 'OR', 'B': 'AND', 'C': 'NAND', 'D': 'NOR'},
        'answer': 'B',
        'solution': 'An AND gate outputs $1$ if and only if all inputs are $1$.',
    },

    # ==================== PHYSICS: 5 NUMERICAL ====================
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Kinematics', 'topic': 'Equations of Motion',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'A car starts from rest with uniform acceleration $4\\text{ m/s}^2$. Find the distance (in m) travelled in $5\\text{ s}$.',
        'options': {},
        'answer': '50',
        'solution': '$s = ut + \\frac{1}{2}at^2 = 0 + \\frac{1}{2}(4)(5^2) = 50\\text{ m}$.',
    },
    {
        'subject': 'Physics', 'year': '1', 'chapter': 'Work, Energy and Power', 'topic': 'Work Done',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'A constant force of $12\\text{ N}$ displaces an object by $5\\text{ m}$ in the direction of force. Find the work done (in J).',
        'options': {},
        'answer': '60',
        'solution': '$W = F \\cdot d = 12 \\times 5 = 60\\text{ J}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Current Electricity', 'topic': 'Ohm Law',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'A $12\\text{ V}$ battery is connected across a $3\\,\\Omega$ resistor. Find the current (in A) flowing through the resistor.',
        'options': {},
        'answer': '4',
        'solution': '$I = \\frac{V}{R} = \\frac{12}{3} = 4\\text{ A}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Current Electricity', 'topic': 'Electrical Power',
        'difficulty': 'medium', 'type': 'numerical', 'ideal': 120,
        'text': 'A $2\\text{ A}$ current flows through a $10\\,\\Omega$ resistor. Find the power dissipated (in W).',
        'options': {},
        'answer': '40',
        'solution': '$P = I^2 R = 2^2 \\times 10 = 40\\text{ W}$.',
    },
    {
        'subject': 'Physics', 'year': '2', 'chapter': 'Atoms and Nuclei', 'topic': 'Radioactivity',
        'difficulty': 'medium', 'type': 'numerical', 'ideal': 120,
        'text': 'The half-life of a radioactive sample is $10\\text{ min}$. Starting with $80\\text{ g}$, how many grams remain after $30\\text{ min}$?',
        'options': {},
        'answer': '10',
        'solution': 'Number of half-lives $n = 30/10 = 3$. Remaining mass $= 80 / 2^3 = 80 / 8 = 10\\text{ g}$.',
    },

    # ==================== CHEMISTRY: 20 SINGLE CHOICE ====================
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Some Basic Concepts of Chemistry', 'topic': 'Mole Concept',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The number of moles of water in $36\\text{ g}$ of $\\text{H}_2\\text{O}$ (molar mass $18\\text{ g/mol}$) is:',
        'options': {'A': '1', 'B': '2', 'C': '3', 'D': '18'},
        'answer': 'B',
        'solution': '$n = \\frac{36}{18} = 2\\text{ mol}$.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Atomic Structure', 'topic': 'Quantum Numbers',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The maximum number of electrons that can be accommodated in a subshell with azimuthal quantum number $l = 2$ is:',
        'options': {'A': '2', 'B': '6', 'C': '10', 'D': '14'},
        'answer': 'C',
        'solution': 'Max electrons $= 2(2l + 1) = 2(5) = 10$ (the $d$-subshell).',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Periodic Classification', 'topic': 'Electronegativity',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'Which element has the highest electronegativity on the Pauling scale?',
        'options': {'A': 'Oxygen', 'B': 'Chlorine', 'C': 'Nitrogen', 'D': 'Fluorine'},
        'answer': 'D',
        'solution': 'Fluorine ($\\chi \\approx 3.98$) is the most electronegative element.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Chemical Bonding', 'topic': 'Hybridisation',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The hybridisation of the carbon atom in methane ($\\text{CH}_4$) is:',
        'options': {'A': '$sp$', 'B': '$sp^2$', 'C': '$sp^3$', 'D': '$sp^3d$'},
        'answer': 'C',
        'solution': 'Carbon in $\\text{CH}_4$ has 4 sigma bonds and 0 lone pairs (steric number 4), so it is $sp^3$ hybridised.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'States of Matter', 'topic': 'Ideal Gas Law',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'At constant temperature, the pressure of a fixed mass of gas is doubled. Its volume becomes:',
        'options': {'A': 'Double', 'B': 'Half', 'C': 'Four times', 'D': 'Unchanged'},
        'answer': 'B',
        'solution': 'By Boyle’s law, $P_1V_1 = P_2V_2$ at constant $T$. Doubling $P$ halves $V$.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Chemical Thermodynamics', 'topic': 'Gibbs Free Energy',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'For a process to be spontaneous at constant temperature and pressure, $\\Delta G$ must be:',
        'options': {'A': 'Positive', 'B': 'Zero', 'C': 'Negative', 'D': 'Infinite'},
        'answer': 'C',
        'solution': 'At constant $T$ and $P$, spontaneity requires $\\Delta G < 0$.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Equilibrium', 'topic': 'pH Calculation',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The pH of a $0.001\\text{ M}$ aqueous $\\text{HCl}$ solution at $25^\\circ\\text{C}$ is:',
        'options': {'A': '1', 'B': '2', 'C': '3', 'D': '11'},
        'answer': 'C',
        'solution': '$[\\text{H}^+] = 10^{-3}\\text{ M} \\implies \\text{pH} = -\\log_{10}(10^{-3}) = 3$.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Redox Reactions', 'topic': 'Oxidation Number',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The oxidation state of manganese in $\\text{KMnO}_4$ is:',
        'options': {'A': '+2', 'B': '+4', 'C': '+6', 'D': '+7'},
        'answer': 'D',
        'solution': '$+1 + x + 4(-2) = 0 \\implies x = +7$.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'General Organic Chemistry', 'topic': 'IUPAC & Aromaticity',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'According to Hückel’s rule, a cyclic, planar, fully conjugated molecule is aromatic if it has:',
        'options': {'A': '$4n\\,\\pi$ electrons', 'B': '$(4n+2)\\,\\pi$ electrons', 'C': '$(2n+1)\\,\\pi$ electrons', 'D': '$6n\\,\\pi$ electrons'},
        'answer': 'B',
        'solution': 'Hückel’s rule requires $(4n + 2)\\,\\pi$ electrons ($n = 0, 1, 2, \\dots$).',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Hydrocarbons', 'topic': 'Alkenes',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'Addition of $\\text{HBr}$ to propene ($\\text{CH}_3-\\text{CH}=\\text{CH}_2$) in the absence of peroxides gives primarily:',
        'options': {'A': '1-bromopropane', 'B': '2-bromopropane', 'C': '1,2-dibromopropane', 'D': 'Propyne'},
        'answer': 'B',
        'solution': 'By Markovnikov’s rule, $\\text{Br}^-$ adds to the more substituted carbon, yielding 2-bromopropane.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Solutions', 'topic': 'Colligative Properties',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'Which of the following $0.1\\text{ M}$ aqueous solutions has the highest boiling point?',
        'options': {'A': 'Glucose', 'B': 'Urea', 'C': '$\\text{NaCl}$', 'D': '$\\text{BaCl}_2$'},
        'answer': 'D',
        'solution': '$\\Delta T_b = i K_b m$. Van’t Hoff factor $i$ is largest for $\\text{BaCl}_2$ ($i \\approx 3$).',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Electrochemistry', 'topic': 'Nernst Equation',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'For a galvanic cell reaction to be spontaneous, the standard cell potential $E^\\circ_{\\text{cell}}$ must be:',
        'options': {'A': 'Negative', 'B': 'Zero', 'C': 'Positive', 'D': 'Less than $-1\\text{ V}$'},
        'answer': 'C',
        'solution': '$\\Delta G^\\circ = -nFE^\\circ_{\\text{cell}}$. For $\\Delta G^\\circ < 0$, $E^\\circ_{\\text{cell}} > 0$.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Chemical Kinetics', 'topic': 'Order of Reaction',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'The half-life of a first-order reaction is independent of:',
        'options': {'A': 'Rate constant', 'B': 'Temperature', 'C': 'Initial concentration', 'D': 'Catalyst'},
        'answer': 'C',
        'solution': 'For a first-order reaction, $t_{1/2} = \\frac{0.693}{k}$, which does not depend on $[A]_0$.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'd and f Block Elements', 'topic': 'Transition Metals',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'Which of the following ions is diamagnetic?',
        'options': {'A': '$\\text{Ti}^{3+}$', 'B': '$\\text{Cu}^{2+}$', 'C': '$\\text{Zn}^{2+}$', 'D': '$\\text{Fe}^{3+}$'},
        'answer': 'C',
        'solution': '$\\text{Zn}^{2+}$ has configuration $[\\text{Ar}]3d^{10}$ with zero unpaired electrons, so it is diamagnetic.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Coordination Compounds', 'topic': 'IUPAC & Coordination Number',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'The coordination number of iron in $[\\text{Fe}(\\text{CN})_6]^{4-}$ is:',
        'options': {'A': '2', 'B': '4', 'C': '6', 'D': '8'},
        'answer': 'C',
        'solution': 'Six monodentate $\\text{CN}^-$ ligands are coordinated to Fe, so the coordination number is 6.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Haloalkanes and Haloarenes', 'topic': 'SN1 vs SN2',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'Which alkyl halide reacts fastest via the $\\text{S}_\\text{N}2$ mechanism?',
        'options': {'A': '$\\text{CH}_3\\text{Br}$', 'B': '$(CH_3)_2CHBr$', 'C': '$(CH_3)_3CBr$', 'D': '$C_6H_5Br$'},
        'answer': 'A',
        'solution': '$\\text{S}_\\text{N}2$ rate increases with less steric hindrance: $\\text{CH}_3\\text{X} > 1^\\circ > 2^\\circ > 3^\\circ$.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Alcohols, Phenols and Ethers', 'topic': 'Acidity',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'Phenol is more acidic than ethanol mainly because:',
        'options': {
            'A': 'Phenol has higher molar mass',
            'B': 'Phenoxide ion is resonance-stabilised',
            'C': 'Ethanol forms hydrogen bonds',
            'D': 'Phenol is insoluble in water',
        },
        'answer': 'B',
        'solution': 'Delocalisation of the negative charge over the benzene ring stabilises the phenoxide ion.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Aldehydes, Ketones and Carboxylic Acids', 'topic': 'Tests',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'Which reagent distinguishes an aldehyde from a ketone by forming a silver mirror?',
        'options': {'A': 'Lucas reagent', 'B': 'Tollens’ reagent', 'C': 'Grignard reagent', 'D': 'Baeyer’s reagent'},
        'answer': 'B',
        'solution': 'Tollens’ reagent (ammoniacal $\\text{AgNO}_3$) oxidises aldehydes to carboxylates and deposits metallic silver.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Amines', 'topic': 'Basicity',
        'difficulty': 'medium', 'type': 'single', 'ideal': 120,
        'text': 'Which of the following is the weakest base in aqueous solution?',
        'options': {'A': '$\\text{CH}_3\\text{NH}_2$', 'B': '$(\\text{CH}_3)_2\\text{NH}$', 'C': '$\\text{C}_6\\text{H}_5\\text{NH}_2$', 'D': '$\\text{NH}_3$'},
        'answer': 'C',
        'solution': 'In aniline ($\\text{C}_6\\text{H}_5\\text{NH}_2$), the nitrogen lone pair delocalises into the benzene ring, lowering basicity.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Biomolecules', 'topic': 'Carbohydrates',
        'difficulty': 'easy', 'type': 'single', 'ideal': 90,
        'text': 'Which of the following is a non-reducing sugar?',
        'options': {'A': 'Glucose', 'B': 'Fructose', 'C': 'Maltose', 'D': 'Sucrose'},
        'answer': 'D',
        'solution': 'In sucrose, the glycosidic linkage connects both anomeric carbons (C1 of glucose and C2 of fructose), leaving no free hemiacetal.',
    },

    # ==================== CHEMISTRY: 5 NUMERICAL ====================
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Some Basic Concepts of Chemistry', 'topic': 'Molarity',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'How many moles of $\\text{NaOH}$ are present in $2\\text{ L}$ of a $1.5\\text{ M}$ $\\text{NaOH}$ solution?',
        'options': {},
        'answer': '3',
        'solution': 'Moles $= \\text{Molarity} \\times \\text{Volume (L)} = 1.5 \\times 2 = 3$.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Equilibrium', 'topic': 'pH and pOH',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'At $25^\\circ\\text{C}$, the pH of a solution is $4$. Find its pOH.',
        'options': {},
        'answer': '10',
        'solution': '$\\text{pH} + \\text{pOH} = 14 \\implies \\text{pOH} = 14 - 4 = 10$.',
    },
    {
        'subject': 'Chemistry', 'year': '1', 'chapter': 'Chemical Bonding', 'topic': 'Sigma Bonds',
        'difficulty': 'easy', 'type': 'numerical', 'ideal': 90,
        'text': 'How many sigma ($\\sigma$) bonds are present in a molecule of ethane ($\\text{C}_2\\text{H}_6$)?',
        'options': {},
        'answer': '7',
        'solution': 'Ethane has 1 $\\text{C}-\\text{C}$ $\\sigma$ bond and 6 $\\text{C}-\\text{H}$ $\\sigma$ bonds, giving 7 $\\sigma$ bonds.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Electrochemistry', 'topic': 'Faraday Laws',
        'difficulty': 'medium', 'type': 'numerical', 'ideal': 120,
        'text': 'How many Faradays of electricity are required to deposit $2\\text{ mol}$ of $\\text{Cu}$ from $\\text{Cu}^{2+}$?',
        'options': {},
        'answer': '4',
        'solution': '$\\text{Cu}^{2+} + 2e^- \\to \\text{Cu}$. Depositing $1\\text{ mol}$ requires $2\\text{ F}$, so $2\\text{ mol}$ requires $4\\text{ F}$.',
    },
    {
        'subject': 'Chemistry', 'year': '2', 'chapter': 'Chemical Kinetics', 'topic': 'First Order Half-Life',
        'difficulty': 'medium', 'type': 'numerical', 'ideal': 120,
        'text': 'A first-order reaction has half-life $20\\text{ min}$. In how many minutes will $75\\%$ of the reactant be consumed?',
        'options': {},
        'answer': '40',
        'solution': '$75\\%$ consumed means $25\\%$ ($1/4 = (1/2)^2$) remains, which takes $2 \\times t_{1/2} = 40\\text{ min}$.',
    },
]


class Command(BaseCommand):
    help = 'Seed a complete, verified 75-question JEE Main Mock Exam (Maths/Physics/Chemistry: 20+5 each, +4/-1, 180 min).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--title',
            default='JEE Main Full Mock Test 1',
            help='Title of the OnlineExam to create or update.',
        )

    def handle(self, *args, **options):
        title = options['title']
        with transaction.atomic():
            template, _ = ensure_jee_main_preset()
            subjects = {s.name: s for s in Subject.objects.filter(name__in=['Maths', 'Physics', 'Chemistry'])}

            questions = []
            for item in JEE_MOCK_QUESTIONS:
                subj = subjects[item['subject']]
                chapter, _ = Chapter.objects.get_or_create(
                    subject=subj,
                    name=item['chapter'],
                    class_year=item['year'],
                )
                q, created = Question.objects.get_or_create(
                    chapter=chapter,
                    question_type=item['type'],
                    text=item['text'],
                    defaults={
                        'topic': item['topic'],
                        'difficulty': item['difficulty'],
                        'options': item['options'],
                        'correct_answer': item['answer'],
                        'solution': item['solution'],
                        'ideal_seconds': item['ideal'],
                        'status': Question.STATUS_READY,
                    },
                )
                if not created and q.status != Question.STATUS_READY:
                    q.status = Question.STATUS_READY
                    q.save(update_fields=['status'])
                q.full_clean()
                questions.append(q)

            now = timezone.now()
            ay = AcademicYear.objects.filter(is_active=True).first()
            if not ay:
                ay = AcademicYear.objects.create(
                    name='2026-2027',
                    is_active=True,
                    start_date=now.date(),
                    end_date=(now + timedelta(days=365)).date(),
                )

            batch, _ = Batch.objects.get_or_create(
                name='JEE Main Mock Batch',
                academic_year=ay,
            )
            mpc_students = Student.objects.filter(is_active=True, section__group__code='MPC')
            if mpc_students.exists():
                batch.students.add(*mpc_students)
            else:
                all_active = Student.objects.filter(is_active=True)
                if all_active.exists():
                    batch.students.add(*all_active)

            exam, _ = OnlineExam.objects.update_or_create(
                title=title,
                defaults={
                    'template': template,
                    'window_start': now - timedelta(minutes=5),
                    'window_end': now + timedelta(days=30),
                    'duration_minutes': 180,
                    'late_entry_minutes': 180,
                    'shuffle_questions': True,
                    'shuffle_options': True,
                    'is_published': False,
                },
            )
            exam.batches.add(batch)

            OnlineExamQuestion.objects.filter(online_exam=exam).delete()
            OnlineExamQuestion.objects.bulk_create([
                OnlineExamQuestion(online_exam=exam, question=q, order=idx)
                for idx, q in enumerate(questions, start=1)
            ])

            errors = exam.validate_question_counts()
            if errors:
                raise RuntimeError('Template count mismatch: ' + ' '.join(errors))

            exam.is_published = True
            exam.save(update_fields=['is_published'])

        self.stdout.write(self.style.SUCCESS(
            f'Created and published "{exam.title}" (ID={exam.pk}) with {len(questions)} questions '
            f'for batch "{batch.name}" ({batch.students.count()} students).'
        ))
