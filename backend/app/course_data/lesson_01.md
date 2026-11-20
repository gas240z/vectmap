# #1 Lesson

Lesson type: Main
Month: 1st month
Date: 07/07/2026
Topics: Python-a Giriş: Dəyişənlər, Input/Output və Sadə Məntiq
Link: https://youtu.be/N6OMojALmH4

## Bu dərs nə haqqındadır? (Python əsasları)

Bu dərsdə proqramlaşdırmanın ən əsas anlayışlarını öyrənəcəksiniz: məlumatı necə saxlamaq, istifadəçidən necə məlumat almaq və ekrana necə çıxarmaq. Bunlar hər bir Python proqramının əsasıdır. Dərsin sonunda isə çox vacib bir sual cavablandırılacaq: klassik proqramlar ilə süni intellekt sistemlərinin fərqi nədir?

## 1. Dəyişənlər — Məlumatı Saxlamaq

Dəyişəni bir qutu kimi təsəvvür edin. Qutunun üzərində bir etiket (ad) var, içərisində isə bir məlumat saxlanılır. Python-da dəyişən yaratmaq üçün ad yazırıq, bərabərlik işarəsi qoyuruq və dəyəri veririk: `ad = "Aysel"`. Sonra həmin qutuya adı ilə müraciət edib dəyəri istənilən vaxt oxuya və ya dəyişə bilərik.

Hər məlumatın bir tipi var. Ən çox işlənən məlumat tipləri bunlardır:

- `int` — tam ədədlər (21, -5, 1000)
- `float` — kəsr ədədlər (1.68, 3.14)
- `str` — mətn, tırnaq içində ("Salam")
- `bool` — məntiqi dəyər, yalnız True və ya False

Dəyişənin tipini type() funksiyası ilə yoxlamaq olar.

```python
ad = "Aysel"
yas = 21
boy = 1.68
telebe_dir = True
print(type(yas))   # <class 'int'>
```

Dəyişən adları hərflə başlamalı, boşluq olmamalı və mənalı seçilməlidir: `yas`, `telebe_sayi`. Eyni dəyişənə yeni dəyər versək, köhnə dəyər silinir.

## 2. Input / Output (İstifadəçi ilə Əlaqə)

Proqram istifadəçi ilə danışmalıdır. Ekrana məlumat çıxarmaq üçün print() funksiyası, istifadəçidən məlumat almaq üçün isə input() funksiyası işlədilir. input() həmişə mətn (str) qaytarır və aldığı cavabı dəyişənin içinə yazırıq.

```python
ad = input("Adınız nədir? ")
yas = int(input("Yaşınız: "))
print(f"Salam, {ad}! Gələn il {yas + 1} yaşın olacaq.")
```

Burada int() mətni tam ədədə çevirir, çünki input() ədəd yazılsa belə onu mətn kimi qaytarır. f-string (f"...") isə dəyişənləri birbaşa cümlənin içinə yerləşdirməyə imkan verir.

## 3. Sadə Məntiq və Əməliyyatlar

Dəyişənlər üzərində riyazi əməliyyatlar aparmaq olar: toplama (+), çıxma (-), vurma (*), bölmə (/), tam bölmə (//), qalıq (%) və qüvvət (**). Müqayisə əməliyyatları isə bool nəticə verir: bərabərdir (==), fərqlidir (!=), böyükdür (>), kiçikdir (<).

Məntiqi əməliyyatlar and, or və not ilə birləşdirilir. Məsələn, yas >= 18 and telebe_dir ifadəsi yalnız hər iki şərt doğru olanda True olur. Beləliklə proqram sadə qərarlar verə bilir: şərtə baxır və nəticəni ekrana çıxarır.

```python
a = 17
b = 5
print(a + b, a // b, a % b)
print(a > b and b > 0)   # True
```

## 4. Klassik Proqramlar vs Süni İntellekt Sistemləri

Klassik proqramda qaydaları insan yazır: məlumat daxil olur, proqram əvvəlcədən yazılmış qaydalara görə işləyir və nəticə çıxarır. Məsələn, spam filtrində proqramçı "əgər mətndə pulsuz sözü varsa, spamdır" qaydasını əl ilə yazır. Bu qaydalar məntiq və şərtlərdən ibarətdir.

Süni intellekt sistemində isə yanaşma tərsinədir: proqrama minlərlə nümunə (məlumat və düzgün cavab) veririk, model isə qaydaları özü öyrənir. Yəni qaydaları əl ilə yazmırıq, onları məlumatdan çıxarırıq. Buna görə AI sistemləri şəkil tanıma, tərcümə və danışıq kimi qaydaları yazmaq çətin olan işlərdə üstündür, klassik proqramlar isə dəqiq qaydası olan işlərdə (hesablama, giriş-çıxış) daha etibarlıdır.
