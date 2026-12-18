"""All user-facing text, in Hindi and English."""

TEXT = {
    "hi": {
        "night": (
            "🔥 {name} जी, सोने से पहले अंगीठी या हीटर बुझा दीजिए और खिड़की थोड़ी खुली रखिए। "
            "बंद कमरे में जलता कोयला जानलेवा गैस बनाता है।"
        ),
        "morning": "🌅 सुप्रभात {name} जी! क्या आप ठीक हैं? कृपया नीचे \"मैं ठीक हूँ\" दबाइए।",
        "nudge": "🔔 {name} जी, आपका जवाब नहीं आया। कृपया \"मैं ठीक हूँ\" दबाइए या \"ठीक\" लिखिए।",
        "ok_button": "✅ मैं ठीक हूँ",
        "thanks": "🙏 धन्यवाद {name} जी! आपके परिवार को बता दिया गया है।",
        "family_alert": (
            "⚠️ ज़रूरी: {name} जी ने {minutes} मिनट से सुबह के चेक-इन का जवाब नहीं दिया।\n"
            "तुरंत फ़ोन करें या किसी पड़ोसी को भेजें। अगर कमरे में अंगीठी जली थी, तो दरवाज़ा-खिड़की खोलें "
            "और 112 पर कॉल करें।\n"
            "कार्बन मोनोऑक्साइड के लक्षण: सिरदर्द, चक्कर, उलझन, उल्टी।"
        ),
        "family_not_well": (
            "🚨 {name} जी ने बताया है कि वे ठीक नहीं हैं / मदद चाहिए। तुरंत फ़ोन करें। "
            "ज़रूरत हो तो 112 पर कॉल करें।"
        ),
        "help_coming": (
            "🙏 {name} जी, आपके परिवार को बता दिया गया है। अगर अंगीठी जल रही है तो तुरंत "
            "दरवाज़ा-खिड़की खोलकर बाहर ताज़ी हवा में आ जाइए।"
        ),
        "family_ok": "✅ {name} जी ने {time} बजे बताया कि वे ठीक हैं।",
        "family_ok_after_alert": "✅ राहत की खबर: {name} जी ने अभी ({time} बजे) जवाब दिया, वे ठीक हैं।",
        "linked_elder": (
            "🙏 नमस्ते {name} जी! अब आपको रोज़ रात {night} बजे अंगीठी बुझाने की याद "
            "और सुबह {morning} बजे एक चेक-इन मिलेगा।"
        ),
        "linked_family": (
            "👨‍👩‍👧 आप {name} जी के परिवार के रूप में जुड़ गए हैं। अगर वे सुबह {escalate} मिनट तक "
            "जवाब न दें, तो हम आपको तुरंत बताएँगे।"
        ),
        "already_linked": "यह लिंक पहले ही किसी और फ़ोन से जुड़ चुका है।",
        "family_full": "इस परिवार में पहले से 5 सदस्य जुड़े हैं।",
        "help": "मैं अंगीठी अलर्ट हूँ 🔥। जुड़ने के लिए अपने परिवार से मिला लिंक खोलिए।",
    },
    "en": {
        "night": (
            "🔥 {name}, before you sleep please put out the angithi or heater and keep a window "
            "slightly open. Burning coal in a closed room makes a deadly gas."
        ),
        "morning": "🌅 Good morning {name}! Are you OK? Please tap \"I'm OK\" below.",
        "nudge": "🔔 {name}, we haven't heard from you. Please tap \"I'm OK\" or type OK.",
        "ok_button": "✅ I'm OK",
        "thanks": "🙏 Thank you {name}! Your family has been told.",
        "family_alert": (
            "⚠️ URGENT: {name} has not answered the morning check-in for {minutes} minutes.\n"
            "Call them now or send a neighbour. If an angithi was burning, open the doors and "
            "windows and call 112.\n"
            "Carbon monoxide symptoms: headache, dizziness, confusion, vomiting."
        ),
        "family_not_well": "🚨 {name} says they are NOT OK / need help. Call them now, and 112 if needed.",
        "help_coming": (
            "🙏 {name}, your family has been told. If an angithi is burning, open the doors and "
            "windows and get to fresh air now."
        ),
        "family_ok": "✅ {name} confirmed they are OK at {time}.",
        "family_ok_after_alert": "✅ Relief: {name} just replied at {time}. They are OK.",
        "linked_elder": (
            "🙏 Namaste {name}! You will now get a reminder to put out the angithi every night "
            "at {night} and a check-in every morning at {morning}."
        ),
        "linked_family": (
            "👨‍👩‍👧 You are now linked as family of {name}. If they don't answer the morning "
            "check-in within {escalate} minutes, we will alert you immediately."
        ),
        "already_linked": "This link is already connected to another phone.",
        "family_full": "This household already has 5 family members linked.",
        "help": "I am Angithi Alert 🔥. Open the link your family shared with you to get started.",
    },
}


def t(language, key, **values):
    table = TEXT.get(language, TEXT["hi"])
    return table[key].format(**values)
