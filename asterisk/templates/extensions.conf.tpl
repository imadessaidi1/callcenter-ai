[from-internal]
; Appeler une extension 10XX
exten => _10XX,1,NoOp(Internal call to ${EXTEN} from ${CALLERID(num)})
 same => n,Dial(PJSIP/${EXTEN},20)
 same => n,Hangup()

; Test audio sur 9000
exten => 9000,1,Answer()
 same => n,Playback(custom/bonjour)
 same => n,Wait(10)
 same => n,Hangup()

exten => 9090,1,Answer()
 same => n,Stasis(voicegw)
 same => n,Wait(10)
 same => n,Hangup()