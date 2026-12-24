"""The console's words in Arabic (the default, right to left) and English.

Every message has both languages; a unit test checks that, and that every key a template uses
exists. Sport, discipline and category names come from the plug-ins' specs, which carry both.
Numbers stay in Western digits, as Egyptian sports media write them (design system).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Final, Literal

type Lang = Literal["ar", "en"]
LANGS: Final[tuple[Lang, ...]] = ("ar", "en")
DEFAULT_LANG: Final[Lang] = "ar"

MONTHS: Final[Mapping[Lang, tuple[str, ...]]] = {
    "ar": (
        "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
        "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
    ),
    "en": (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ),
}  # fmt: skip

SPORTS: Final[Mapping[str, tuple[str, str]]] = {
    "squash": ("إسكواش", "Squash"),
    "swimming": ("سباحة", "Swimming"),
    "fencing": ("مبارزة", "Fencing"),
    "pentathlon": ("الخماسي الحديث", "Modern pentathlon"),
}

# Each message in Arabic, then in English.
MESSAGES: Final[Mapping[str, tuple[str, str]]] = {
    # layout
    "brand": ("أبطال النيل", "Abtal El Nile"),
    "console": ("لوحة المحتوى", "Curator console"),
    "nav.queue": ("قائمة المراجعة", "Review queue"),
    "nav.upload": ("رفع ملف CSV", "Upload a CSV"),
    "nav.enter": ("إدخال نتيجة", "Enter a result"),
    "nav.athletes": ("اللاعبون", "Athletes"),
    "nav.audit": ("سجل التغييرات", "Audit log"),
    "nav.sign_out": ("تسجيل الخروج", "Sign out"),
    "nav.other_lang": ("English", "العربية"),
    "role.curator": ("أمين محتوى", "Curator"),
    "role.editor": ("محرر", "Editor"),
    "skip": ("انتقل إلى المحتوى", "Skip to content"),
    # sign-in
    "auth.sign_in": ("تسجيل الدخول", "Sign in"),
    "auth.signed_out": ("تم تسجيل خروجك.", "You are signed out."),
    "auth.failed": ("تعذّر تسجيل الدخول. حاول مرة أخرى.", "Sign-in didn't work. Try again."),
    "auth.no_role": (
        "حسابك لا يملك دور أمين المحتوى أو المحرر. اطلب الدور من مسؤول المنصة.",
        "Your account has neither the curator nor the editor role. Ask an administrator for one.",
    ),
    "auth.expired": (
        "انتهت صلاحية الصفحة. أعد تحميلها وحاول مرة أخرى.",
        "This page has expired. Reload it and try again.",
    ),
    # statuses
    "review.pending": ("بانتظار المراجعة", "Pending"),
    "review.verified": ("تم التحقق", "Verified"),
    "review.rejected": ("مرفوضة", "Rejected"),
    "review.published": ("منشورة", "Published"),
    "match.unmatched": ("بلا لاعب", "No athlete"),
    "match.suggested": ("مطابقة مقترحة", "Suggested"),
    "match.confirmed": ("لاعب مؤكد", "Confirmed"),
    "match.new": ("لاعب جديد", "New athlete"),
    "batch.received": ("قيد التجهيز", "Processing"),
    "batch.staged": ("جاهزة للمراجعة", "Ready to review"),
    "batch.failed": ("فشلت", "Failed"),
    "level.local": ("محلية", "Local"),
    "level.national": ("وطنية", "National"),
    "level.continental": ("قارية", "Continental"),
    "level.world": ("دولية", "World"),
    "round.heat": ("التصفيات", "Heats"),
    "round.semi": ("نصف النهائي", "Semi-final"),
    "round.final": ("النهائي", "Final"),
    "round.draw": ("القرعة كاملة", "Whole draw"),
    "gender.m": ("ذكر", "Male"),
    "gender.f": ("أنثى", "Female"),
    # the queue
    "queue.title": ("قائمة المراجعة", "Review queue"),
    "queue.filter.status": ("الحالة", "Status"),
    "queue.filter.match": ("المطابقة", "Athlete"),
    "queue.filter.sport": ("الرياضة", "Sport"),
    "queue.filter.all": ("الكل", "All"),
    "queue.filter.apply": ("تصفية", "Filter"),
    "queue.batch_only": ("نتائج دفعة واحدة فقط.", "Showing one batch only."),
    "queue.all_batches": ("عرض كل الدفعات", "Show every batch"),
    "queue.col.event": ("البطولة", "Competition"),
    "queue.col.date": ("التاريخ", "Date"),
    "queue.col.athlete": ("اللاعب", "Athlete"),
    "queue.col.rank": ("المركز", "Rank"),
    "queue.col.status": ("الحالة", "Status"),
    "queue.col.select": ("اختيار", "Select"),
    "queue.problems": ("{count} مشكلة", "{count} problems"),
    "queue.empty": ("لا توجد نتائج هنا.", "Nothing here."),
    "queue.next": ("الصفحة التالية", "Next page"),
    "queue.first": ("الصفحة الأولى", "First page"),
    "queue.publish": ("نشر المحدد", "Publish selected"),
    "queue.publish_hint": (
        "يمكن نشر النتائج التي تم التحقق منها فقط، وللمحررين فقط.",
        "Only verified results can be published, and only by editors.",
    ),
    "queue.published": (
        "نُشرت {published}، ولم تُنشر {failed}.",
        "{published} published, {failed} not.",
    ),
    "queue.unnamed": ("بلا اسم", "No name"),
    # bulk curation (build step 15d)
    "queue.source_only": ("نتائج {source} فقط.", "Only {source}'s results."),
    "queue.all_results": ("عرض كل النتائج", "Show all results"),
    "bulk.title": ("إجراءات جماعية", "Bulk actions"),
    "bulk.scope": (
        "تشمل النتائج المعلّقة في هذا العرض: الدفعة والرياضة المختارتين.",
        "Covers the pending results in this view: the batch and sport chosen above.",
    ),
    "bulk.create": ("إنشاء اللاعبين من معرّفات المصدر", "Create athletes from source IDs"),
    "bulk.create_hint": (
        "لاعب واحد لكل معرّف مصدر لم يُطابَق بعد. يُترك للمراجعة اليدوية من يشبه لاعبًا موجودًا.",
        "One athlete per source ID still waiting. Anyone who looks like an existing athlete is "
        "left for you to match.",
    ),
    "bulk.created": (
        "أُنشئ {created} لاعبًا، ورُبط {linked}، وطوبقت {rows} نتيجة.",
        "{created} athletes created, {linked} linked, {rows} results matched.",
    ),
    "bulk.left": ("تُرك {count} للمراجعة اليدوية", "{count} left for you"),
    "bulk.approve": ("اعتماد الكل", "Approve all"),
    "bulk.approve_hint": (
        "تحقّق ونشر كل نتيجة جاهزة، حتى {max} في المرة. لا تُعتمد نتائج أدخلتها بنفسك.",
        "Verify and publish every ready result, up to {max} at a time. Results you entered "
        "yourself are never included.",
    ),
    "bulk.approved": (
        "تم التحقق من {verified} ونُشرت {published}، ولم تُنشر {failed}.",
        "{verified} verified and {published} published, {failed} not.",
    ),
    "bulk.remaining": (
        "بقيت {count} نتيجة جاهزة: اضغط «اعتماد الكل» مرة أخرى.",
        "{count} ready results remain: press Approve all again.",
    ),
    "bulk.skipped": ("تُركت {count}:", "{count} left:"),
    "bulk.skip.entered_by_you": ("أدخلتها بنفسك", "entered by you"),
    "bulk.skip.has_problems": ("بها مشكلات", "have problems"),
    "bulk.skip.no_athlete": ("بلا لاعب مؤكد", "no confirmed athlete"),
    "bulk.by_name": ("إنشاء اللاعبين من الأسماء…", "Create athletes from names…"),
    "bulk.by_name_hint": (
        "للنتائج التي لا تحمل معرّف مصدر: تختار أنت الأسماء التي تخص لاعبًا واحدًا.",
        "For results without a source ID: you choose which names are one athlete.",
    ),
    # create athletes from names
    "names.title": ("إنشاء اللاعبين من الأسماء", "Create athletes from names"),
    "names.intro": (
        "نتائج بلا معرّف مصدر، مجمّعة حسب الرياضة والاسم كما ورد بالضبط. اختر فقط الأسماء التي "
        "تخص لاعبًا واحدًا بلا شك: يُنشأ لكل اسم تختاره لاعب واحد وتُطابق معه كل نتائجه، "
        "ويُسجَّل القرار باسمك. الاسم وحده لا يكفي للمطابقة دون قرارك.",
        "Results without a source ID, grouped by sport and the name exactly as written. Choose "
        "only names that are clearly one person: each name you choose gets one new athlete and "
        "all of its results, and the decision is recorded as yours. A name alone never matches "
        "without you.",
    ),
    "names.choose_all": ("اختيار كل ما يمكن إنشاؤه", "Choose every name that can be created"),
    "names.choose_none": ("إلغاء الاختيار", "Clear the choice"),
    "names.col.name": ("الاسم كما ورد", "Name as written"),
    "names.col.gender": ("الفئة", "Gender"),
    "names.col.results": ("النتائج", "Results"),
    "names.col.competitions": ("البطولات", "Competitions"),
    "names.col.dates": ("التواريخ", "Dates"),
    "names.create": ("إنشاء لاعب لكل اسم مختار", "Create one athlete per chosen name"),
    "names.none_chosen": ("لم تختر أي اسم.", "You didn't choose any name."),
    "names.empty": (
        "لا توجد نتائج معلّقة بلا معرّف مصدر.",
        "No pending results without a source ID.",
    ),
    "names.created": (
        "أُنشئ {created} لاعبًا وطوبقت {rows} نتيجة.",
        "{created} athletes created and {rows} results matched.",
    ),
    "names.back": ("العودة إلى القائمة", "Back to the queue"),
    # one staged result
    "staged.title": ("مراجعة نتيجة", "Review a result"),
    "staged.back": ("العودة إلى القائمة", "Back to the queue"),
    "staged.as_staged": ("النتيجة كما وردت", "The result as staged"),
    "staged.competition": ("البطولة", "Competition"),
    "staged.level": ("المستوى", "Level"),
    "staged.round": ("الدور", "Round"),
    "staged.date": ("التاريخ", "Date"),
    "staged.discipline": ("المنافسة", "Discipline"),
    "staged.category": ("الفئة", "Category"),
    "staged.rank": ("المركز", "Rank"),
    "staged.payload": ("تفاصيل الرياضة", "Sport details"),
    "staged.source": ("المصدر", "Source"),
    "staged.open_source": ("افتح صفحة المصدر", "Open the source"),
    "staged.no_source": ("لا يوجد رابط للمصدر.", "No source link."),
    "staged.athlete_as_written": ("اللاعب كما ورد", "The athlete as written"),
    "staged.name_ar": ("الاسم بالعربية", "Arabic name"),
    "staged.name_en": ("الاسم بالإنجليزية", "English name"),
    "staged.birth_date": ("تاريخ الميلاد", "Birth date"),
    "staged.club": ("النادي", "Club"),
    "staged.external_id": ("المعرّف في المصدر", "Source ID"),
    "staged.entered_by": ("أدخلها", "Entered by"),
    "staged.verified_by": ("تحقق منها", "Verified by"),
    "staged.rejected_because": ("سبب الرفض", "Rejected because"),
    "staged.problems": ("مشكلات يجب إصلاحها قبل النشر", "Problems to fix before publishing"),
    "staged.published_as": ("نُشرت بالمعرّف {id}.", "Published as {id}."),
    # matching
    "match.title": ("من هو اللاعب؟", "Who is the athlete?"),
    "match.current": ("اللاعب المرتبط", "Linked athlete"),
    "match.candidates": ("لاعبون محتملون", "Possible athletes"),
    "match.score": ("التطابق {score}٪", "{score}% match"),
    "match.confirm": ("هذا هو اللاعب", "This is the athlete"),
    "match.none": ("لا يوجد لاعب مشابه.", "No similar athlete."),
    "match.new_title": ("أو أنشئ لاعبًا جديدًا", "Or create a new athlete"),
    "match.given_ar": ("الاسم الأول بالعربية", "Given name in Arabic"),
    "match.family_ar": ("اسم العائلة بالعربية", "Family name in Arabic"),
    "match.given_en": ("الاسم الأول بالإنجليزية", "Given name in English"),
    "match.family_en": ("اسم العائلة بالإنجليزية", "Family name in English"),
    "match.gender": ("النوع", "Gender"),
    "match.birth_date": ("تاريخ الميلاد (اختياري)", "Birth date (optional)"),
    "match.create": ("إنشاء اللاعب", "Create the athlete"),
    "match.names_hint": (
        "اكتب الاسمين بلغة واحدة على الأقل.",
        "Give both names in at least one language.",
    ),
    # review actions
    "review.title": ("القرار", "Decision"),
    "review.verify": ("تأكيد صحة النتيجة", "Verify"),
    "review.verify_hint": (
        "يتحقق محرر غير الذي أدخل النتيجة.",
        "An editor other than whoever entered it verifies.",
    ),
    "review.reject": ("رفض", "Reject"),
    "review.reason": ("سبب الرفض", "Reason"),
    "review.publish": ("نشر", "Publish"),
    "review.editors_only": (
        "التحقق والرفض والنشر للمحررين فقط.",
        "Verifying, rejecting and publishing are for editors.",
    ),
    "done.matched": ("تم ربط اللاعب.", "Athlete linked."),
    "done.verified": ("تم التحقق من النتيجة.", "Result verified."),
    "done.rejected": ("تم رفض النتيجة.", "Result rejected."),
    "done.published": ("تم نشر النتيجة.", "Result published."),
    "done.entered": ("تم إدخال النتيجة، وتنتظر المراجعة.", "Result entered: it waits for review."),
    "done.edited": ("تم حفظ التعديل.", "Changes saved."),
    "done.corrected": ("تم نشر التصحيح.", "Correction published."),
    "done.retracted": ("تم سحب النتيجة.", "Result retracted."),
    "done.alias_added": ("أُضيف الاسم.", "Name added."),
    "done.merged": ("تم الدمج: هذا هو اللاعب الباقي.", "Merged: this is the athlete who stays."),
    # athletes
    "athlete.find": ("فتح لاعب", "Open an athlete"),
    "athlete.find_by": ("رابط صفحته العامة أو اختصارها", "Their public page address, or its slug"),
    "athlete.find_hint": (
        "ابحث عنه في الموقع ثم انسخ الرابط:",
        "Find them on the site, then copy the address:",
    ),
    "athlete.public_search": ("البحث في الموقع", "Search the site"),
    "athlete.open": ("فتح", "Open"),
    "athlete.public_page": ("الصفحة العامة", "Public page"),
    "athlete.status.active": ("نشط", "Active"),
    "athlete.status.merged": ("مدموج", "Merged"),
    "athlete.merged_into": ("دُمج هذا اللاعب في:", "This athlete was merged into"),
    "athlete.details": ("البيانات", "Details"),
    "athlete.governorate": ("المحافظة", "Governorate"),
    "athlete.rename_hint": (
        "الاسم القديم يبقى اسمًا بديلًا، فتظل الاستيرادات تتعرف عليه.",
        "An old name stays as an alias, so imports still recognise it.",
    ),
    "athlete.aliases": ("أسماء أخرى", "Other names"),
    "athlete.alias_name": ("الاسم", "Name"),
    "athlete.alias_lang": ("اللغة", "Language"),
    "athlete.alias_add": ("إضافة الاسم", "Add the name"),
    "athlete.merge": ("دمج في لاعب آخر", "Merge into another athlete"),
    "athlete.merge_hint": (
        "إذا كان هذا السجل مكررًا: تنتقل نتائجه ومعرّفاته وأسماؤه إلى اللاعب الباقي، "
        "ويُحوَّل رابطه إليه. لا تراجع.",
        "If this record is a duplicate: its results, source IDs and names move to the athlete "
        "who stays, and its address redirects there. This can't be undone.",
    ),
    "athlete.merge_into": (
        "اللاعب الباقي (رابطه أو اختصاره)",
        "The athlete who stays (address or slug)",
    ),
    "athlete.merge_submit": ("دمج", "Merge"),
    # the audit log
    "audit.title": ("سجل التغييرات", "Audit log"),
    "audit.history": ("سجل التغييرات", "History"),
    "audit.entity_type": ("النوع", "Kind"),
    "audit.entity_id": ("المعرّف", "ID"),
    "audit.actor": ("من", "Who"),
    "audit.at": ("متى (UTC)", "When (UTC)"),
    "audit.action": ("ماذا", "What"),
    "audit.record": ("السجل", "Record"),
    "audit.change": ("التغيير", "Change"),
    "audit.show": ("عرض", "Show"),
    "audit.older": ("الأقدم", "Older"),
    "audit.kind.staged_result": ("نتيجة قيد المراجعة", "Staged result"),
    "audit.kind.result": ("نتيجة منشورة", "Published result"),
    "audit.kind.athlete": ("لاعب", "Athlete"),
    "audit.kind.ingestion_batch": ("دفعة", "Batch"),
    # entering a result by hand (US-10)
    "enter.title": ("إدخال نتيجة", "Enter a result"),
    "enter.hint": (
        "نتيجة واحدة بنفس حقول ملف CSV. تنتظر المراجعة، ويتحقق منها محرر آخر.",
        "One result, with the same fields as the CSV template. It waits for review, and "
        "another editor verifies it.",
    ),
    "enter.refused": ("لم تُحفظ النتيجة: صحّح الحقول المعلَّمة.", "Not saved: fix the fields marked."),
    "enter.change_sport": ("تغيير الرياضة", "Change sport"),
    "enter.event": ("البطولة والمنافسة", "Competition and event"),
    "enter.source_url": ("رابط المصدر", "Source URL"),
    "enter.sport_fields": ("بيانات {sport}", "{sport} details"),
    "enter.submit": ("حفظ للمراجعة", "Save for review"),
    # fixing a staged row (US-11)
    "edit.title": ("تصحيح هذا السطر", "Fix this row"),
    "edit.hint": (
        "من يعدّل السطر لا يتحقق منه، مثل من أدخله.",
        "Whoever edits the row can't verify it, like whoever entered it.",
    ),
    "edit.submit": ("حفظ التعديل", "Save changes"),
    # a published result
    "published.title": ("النتيجة المنشورة", "The published result"),
    "published.status.published": ("منشورة", "Published"),
    "published.status.superseded": ("مستبدلة", "Superseded"),
    "published.status.retracted": ("مسحوبة", "Retracted"),
    "published.corrected_since": ("صُححت منذ نشرها.", "Corrected since it was published."),
    "published.correct": ("تصحيح النتيجة", "Correct the result"),
    "published.correct_submit": ("نشر التصحيح", "Publish the correction"),
    "published.old_schema": (
        "هذه النتيجة بصيغة قديمة: صحّحها عبر واجهة البرمجة.",
        "This result uses an older format: correct it through the API.",
    ),
    "published.retract": ("سحب النتيجة", "Retract the result"),
    "published.retract_hint": (
        "السحب نهائي، ويُعاد حساب التصنيفات والأرقام القياسية.",
        "Retracting is final; rankings and records are rebuilt.",
    ),
    "published.retract_submit": ("سحب النتيجة", "Retract"),
    # upload and batches
    "upload.title": ("رفع نتائج من ملف CSV", "Upload results from a CSV"),
    "upload.sport": ("الرياضة", "Sport"),
    "upload.file": ("الملف", "File"),
    "upload.submit": ("رفع", "Upload"),
    "upload.hint": (
        "ملف UTF-8 بصف عناوين. كل صف يُراجع قبل أن يُنشر.",
        "A UTF-8 file with a header row. Every row is reviewed before anything is published.",
    ),
    "upload.templates": ("القوالب", "Templates"),
    "upload.template": ("قالب {sport}", "{sport} template"),
    "batch.title": ("دفعة", "Batch"),
    "batch.file": ("الملف", "File"),
    "batch.rows": ("الصفوف", "Rows"),
    "batch.staged_count": ("جاهزة للمراجعة", "Staged"),
    "batch.invalid": ("بها مشكلات", "With problems"),
    "batch.duplicates": ("مكررة من قبل", "Already staged"),
    "batch.processing": (
        "يجري تجهيز الصفوف. ستتحدث هذه الصفحة عند الانتهاء.",
        "The rows are being staged. This page updates when it's done.",
    ),
    "batch.skipped": ("صفوف لم تُجهَّز", "Rows not staged"),
    "batch.row": ("الصف", "Row"),
    "batch.review": ("مراجعة هذه الدفعة", "Review this batch"),
    # errors
    "error.title": ("لم يتم ذلك", "That didn't work"),
    "error.role-required": ("دورك لا يسمح بذلك.", "Your role does not allow this."),
    "error.self-verification": (
        "لا يمكنك التحقق من نتيجة أدخلتها بنفسك.",
        "You can't verify a result you entered.",
    ),
    "error.not-found": ("غير موجود.", "Not found."),
    "error.invalid-input": (
        "لا يمكن استخدام المدخلات كما هي.",
        "The input can't be used as it is.",
    ),
    "error.invalid-athlete": ("بيانات اللاعب غير صالحة.", "The athlete's details are not valid."),
    "error.invalid-transition": (
        "غير ممكن في الحالة الحالية.",
        "Not possible in the current state.",
    ),
    "error.not-ready": ("النتيجة ليست جاهزة لذلك بعد.", "The result isn't ready for that yet."),
    "error.athlete-merged": (
        "هذا اللاعب دُمج في لاعب آخر.",
        "That athlete was merged into another.",
    ),
    "error.external-id-taken": (
        "معرّف المصدر مرتبط بلاعب آخر.",
        "The source ID belongs to another athlete.",
    ),
    "error.invalid-result": (
        "النتيجة تخالف قواعد رياضتها.",
        "The result breaks its sport's rules.",
    ),
    "error.invalid-competition": (
        "بيانات البطولة غير صالحة.",
        "The competition details are not valid.",
    ),
    "error.unknown-in-catalog": ("غير موجود في قائمة الرياضة.", "Not in the sport's catalog."),
    "error.unknown-sport": ("هذه الرياضة غير مثبتة.", "That sport isn't installed."),
    "error.file-too-large": ("الملف أكبر من المسموح.", "The file is too large."),
    "error.detail": ("التفاصيل (بالإنجليزية)", "Details"),
    # the public site
    "site.nav.home": ("الرئيسية", "Home"),
    "site.nav.athletes": ("الأبطال", "Athletes"),
    "site.nav.competitions": ("البطولات", "Competitions"),
    "site.nav.rankings": ("التصنيفات", "Rankings"),
    "site.nav.records": ("الأرقام القياسية", "Records"),
    "site.home.tagline": ("منصة كل الرياضيين المصريين", "Every Egyptian athlete, in one place"),
    "site.home.title": ("أبطالنا في كل ملاعب العالم", "Our champions, everywhere they play"),
    "site.home.lead": (
        "نتائجهم وتصنيفاتهم وأرقامهم القياسية، بالعربي وبمصادرها، في مكان واحد.",
        "Their results, rankings and national records, with every source, in one place.",
    ),
    "site.home.athletes": ("بطلًا وبطلة", "athletes"),
    "site.home.sports": ("رياضات", "sports"),
    "site.home.by_sport": (
        "كل مصري. كل بطولة. كل نتيجة.",
        "Every Egyptian. Every event. Every result.",
    ),
    "unit.points": ("نقطة", "points"),
    "unit.kg": ("كجم", "kg"),
    "unit.placement": ("مركز", "placing"),
    "site.home.events_count": ("{count} منافسة", "{count} events"),
    "site.home.categories_count": ("{count} فئة", "{count} categories"),
    "site.home.see_rankings": ("التصنيف الوطني", "National ranking"),
    "site.home.latest": ("أحدث البطولات", "Latest competitions"),
    "site.search.label": ("ابحث عن بطل", "Find an athlete"),
    "site.search.placeholder": ("الاسم بالعربي أو بالإنجليزي", "A name, in Arabic or English"),
    "site.search.submit": ("ابحث", "Search"),
    "site.search.none": ("لا يوجد بطل بهذا الاسم بعد.", "No athlete by that name yet."),
    "site.search.down": (
        "البحث متوقف مؤقتًا. جرّب بعد قليل.",
        "Search is down for a moment. Try again shortly.",
    ),
    "site.search.count": ("{count} نتيجة", "{count} found"),
    "site.filter.sport": ("الرياضة", "Sport"),
    "site.filter.gender": ("النوع", "Gender"),
    "site.filter.all": ("الكل", "All"),
    "site.gender.m": ("رجال", "Men"),
    "site.gender.f": ("سيدات", "Women"),
    "site.more": ("المزيد", "More"),
    "site.athlete.latest": ("آخر النتائج", "Latest results"),
    "site.athlete.all_results": ("كل النتائج", "All results"),
    "site.athlete.rank": ("التصنيف الوطني", "National ranking"),
    "site.athlete.results": ("نتيجة منشورة", "published results"),
    "site.athlete.titles": ("لقبًا", "titles"),
    "site.athlete.born": ("مواليد {year}", "Born {year}"),
    "site.athlete.club": ("النادي", "Club"),
    "site.athlete.records": ("أرقام قياسية يحملها", "National records held"),
    "site.athlete.no_results": ("لا نتائج منشورة بعد.", "No published results yet."),
    "site.result.source": ("المصدر", "Source"),
    "site.result.corrected": ("نتيجة مصححة", "Corrected"),
    "site.competitions.title": ("البطولات", "Competitions"),
    "site.competition.events": ("المنافسات", "Events"),
    "site.competition.placings": ("الترتيب", "Placings"),
    "site.competition.none": (
        "لا نتائج منشورة في هذه المنافسة.",
        "No published results in this event.",
    ),
    "site.competition.dates": ("{start} إلى {end}", "{start} to {end}"),
    "site.rankings.title": ("التصنيف الوطني", "National ranking"),
    "site.rankings.season": ("موسم {season}", "{season} season"),
    "site.rankings.pick": ("اختر المنافسة والفئة", "Pick an event and category"),
    "site.rankings.none": ("لا تصنيف لهذا الموسم بعد.", "No ranking for this season yet."),
    "site.records.title": ("الأرقام القياسية الوطنية", "National records"),
    "site.records.none": ("لا أرقام قياسية لهذه الرياضة.", "No national records for this sport."),
    "site.records.history": ("مع السجل", "With history"),
    "site.records.previous": ("سابق", "Previous"),
    "site.footer.source": (
        "المصدر: نتائج منشورة بعد مراجعة المحررين، ولكل نتيجة رابط لمصدرها.",
        "Source: results published after editors' review; every result links to its source.",
    ),
    "site.footer.updated": ("آخر تحديث {when}", "Last updated {when}"),
    "site.not_found": ("هذه الصفحة غير موجودة.", "This page doesn't exist."),
    "site.back_home": ("إلى الرئيسية", "Back home"),
}  # fmt: skip


@dataclass(frozen=True)
class Translator:
    lang: Lang

    @property
    def dir(self) -> str:
        return "rtl" if self.lang == "ar" else "ltr"

    @property
    def other(self) -> Lang:
        return "en" if self.lang == "ar" else "ar"

    def __call__(self, key: str, **values: object) -> str:
        ar, en = MESSAGES[key]
        text = ar if self.lang == "ar" else en
        return text.format(**values) if values else text

    def pick(self, ar: str | None, en: str | None) -> str:
        """The name in this language, else in the other; '' when neither is known."""
        first, second = (ar, en) if self.lang == "ar" else (en, ar)
        return first or second or ""

    def sport(self, key: str) -> str:
        names = SPORTS.get(key)
        return self.pick(*names) if names else key

    def date(self, value: date | None) -> str:
        if value is None:
            return ""
        return f"{value.day} {MONTHS[self.lang][value.month - 1]} {value.year}"


def parse_lang(value: str | None) -> Lang:
    return "en" if value == "en" else DEFAULT_LANG
