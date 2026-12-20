# RelayLab का सुरक्षित संचालन

## सबसे पहले operator password बदलें

पहले से चैट में लिखा password दोबारा इस्तेमाल न करें। नीचे के कदम अपने निजी कंप्यूटर पर करें। स्क्रीन रिकॉर्डिंग और स्क्रीन शेयरिंग बंद रखें। GitHub, Render और Neon पर अपने recovery विकल्प पहले जाँच लें।

1. [Repository](https://github.com/koltevivek16-max/RelayLab) खोलें। **Code → Download ZIP** चुनें, ZIP निकालें और जिस folder में `make_verifier.py` है उसे VS Code में खोलें। Python 3.12 या 3.13 इस्तेमाल करें।
2. **Terminal → New Terminal** खोलें। Windows में ये commands अलग-अलग चलाएँ।

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe make_verifier.py
```

macOS या Linux पर ये commands चलाएँ।

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python make_verifier.py
```

3. Password manager में एक नया अलग password बनाएँ। कम से कम 15 अक्षर रखें। उसे terminal में दो बार भरें। टाइप करते समय अक्षर दिखेंगे नहीं। गलत repeat होने पर कोई बदलाव नहीं होता।
4. Terminal से पूरी output line कॉपी करें। इसमें बीच में एक dot होगा। यह **verifier** है। इसे private रखें। नया password Render के environment में सीधे दर्ज नहीं करना है।
5. [Render](https://dashboard.render.com/) में **relaylab → Environment → Edit** खोलें। मौजूदा **RELAY_VERIFIER** की value बदलें। **OPERATOR_PASSWORD, RELAY_DATA_KEY, RELAY_PRIMARY_URL, RELAY_BACKUP_URL** न बदलें। पुराने encryption root के बिना encrypted data और backup पढ़ना बंद हो सकता है।
6. **Save and deploy** चुनें। Live आने पर [Console](https://relaylab.onrender.com/console) को private window में खोलें। मौजूदा operator username और नया password भरें। [Release check](https://relaylab.onrender.com/release-check) में migration_complete true, backup verified और separate_backup true देखें।
7. Login विफल हो तो verifier दोबारा बनाएँ और केवल RELAY_VERIFIER ठीक करें। पहले चरण की सफलता के बाद ही 2FA शुरू करें।

## फोन पर authenticator जोड़ें

1. फोन में automatic date/time चालू करें। अपने authenticator app में **+ → Enter a setup key** चुनें।
2. उसी निजी terminal में Windows पर `.\.venv\Scripts\python.exe make_verifier.py --authenticator` चलाएँ। macOS/Linux पर `.venv/bin/python make_verifier.py --authenticator` चलाएँ।
3. App में account name **RelayLab operator** और terminal में बनी setup key भरें। Time-based, 6 digits, SHA1, 30 seconds रखें। फोन में दिखने वाला code उसी terminal में भरें। **Confirmed** दिखना चाहिए। विफल हो तो उस अधूरी entry को हटाकर नई key से शुरू करें।
4. Setup key की recovery copy सुरक्षित offline रखें। Render में **Environment → Edit → Add variable** से **RELAY_TOTP_SECRET** बनाएँ। Value में verified setup key डालें। छह अंक वाला बदलता हुआ code यहाँ नहीं डालना है।
5. **Save and deploy** करें। नया code आने दें। Private window में Console खोलकर username, नया password और नया code भरें। एक code दो बार इस्तेमाल नहीं हो सकता। दूसरे login के लिए अगला code आने दें।
6. फोन खोने पर सुरक्षित Render access से नई verified setup key और नया password verifier लगाएँ। Encryption root न बदलें। **Manage teams → Sign out all operator sessions** से सभी operator sessions बंद हो सकते हैं। इससे workspace API keys revoke नहीं होतीं।
7. Terminal बंद करें और clipboard साफ़ करें। Password, seed, verifier, OTP, invitation, API key या database URL chat, issue या screenshot में न भेजें।

## बिना भुगतान के billing और integration जाँचें

Console में login के बाद **Manage teams → Billing sandbox** खोलें। Monthly या yearly चुनें। **Start test → Renew → Simulate failure → Retry payment → Download → Cancel subscription** आज़माएँ। Revenue simulated है। Retry पुराने बकाया invoice को paid दिखाता है। Reset से सिर्फ़ sandbox history साफ़ होती है। Redis में sandbox की state आखिरी बदलाव के 24 घंटे बाद या cache खोने पर हट सकती है। ये sample prices हैं। Customer का quota नहीं बदलता।

Razorpay का अलग test account हो तभी test integration चालू करें। Test dashboard में INR 499 का monthly या INR 4990 का yearly plan बनाएँ, interval 1 रखें। Render में RAZORPAY_TEST_KEY_ID, RAZORPAY_TEST_KEY_SECRET और RAZORPAY_TEST_MONTHLY_PLAN या RAZORPAY_TEST_YEARLY_PLAN डालें। सिर्फ़ rzp_test_ ID मान्य है। Redeploy के बाद test subscription बनाएँ। Authentication और simulated charges Razorpay test dashboard में करें। Refresh से स्थिति जाँचें। Network timeout पर दोबारा create करने से पहले provider dashboard देखें। Sandbox reset होने पर provider की subscription बनी रह सकती है। Live checkout, असली कार्ड, KYC या ग्राहक data की जरूरत नहीं है।

External webhook के लिए केवल अपना या स्पष्ट अनुमति वाला HTTPS endpoint चुनें। अलग test workspace बनाएँ। [Receiver और signature guide](pilot.md) के अनुसार raw body और timestamp जाँचें। पहले 503 और फिर 204 लौटाएँ। Delivery detail में दोनों प्रयास, समान Relay-Id और receiver पर सिर्फ एक business action जाँचें। Real customer data न भेजें।

## Monitoring और backup

[Service health](https://relaylab.onrender.com/ready) सीधे जाँचें। Operator panel खुला रहने पर queue और backup हर मिनट refresh होते हैं। [GitHub Actions](https://github.com/koltevivek16-max/RelayLab/actions) में RelayLab service health workflow की failure notifications अपने GitHub notification settings में चालू रखें। Scheduled checks के बीच outage छूट सकता है। Free service सो सकती है। Release check में receipt उसी release की होती है, हर बार नया event नहीं भेजा जाता।

Backup fail हो तो Manage teams से encrypted snapshot की स्वतंत्र copy डाउनलोड करें। मूल encryption root को अलग सुरक्षित रखें। Recovery केवल खाली, अलग database में जाँचें। पुराने database को writable fallback न बनाएँ।
