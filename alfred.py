import llm_engine
from llm_engine import USER_NAME
import voice_engine
import stt_engine
import shared
import cron_engine
import security_engine
import vision_engine
import study_mentor
import greeting_engine
import persona_engine
import care_engine
import plans_engine
import context_engine
import routine_engine
import tripwire_engine
import gesture_engine
import threading
import commands
import time
import random
import queue
import pyaudio
import json
import struct
import sys
import directed_speech_engine
import latency_trace

voice_engine.add_playback_listener(latency_trace.on_playback)

# How long Alfred stays in conversation (no wake word needed) after the last exchange
CONVERSATION_WINDOW = float(__import__("os").getenv("ALFRED_CONVERSATION_WINDOW", "30"))


PATIENCE = 2.0      # seconds of silence before he says that he is on it


def first_words(sentences):
    """What he says first. If he is doing something for you and it takes a while, that is said rather than nothing;
    not for a conversation, where the answer may still turn out to be [IGNORE]."""
    import agent_brain
    started = time.time()
    while True:
        try:
            return sentences.get(timeout=0.1)
        except queue.Empty:
            if agent_brain.working and not agent_brain.asked_to_wait and time.time() - started >= PATIENCE:
                agent_brain.asked_to_wait = True
                said = random.choice(voice_engine.WAIT_PHRASES).format(h=persona_engine.get_active_persona().honorific)
                print(f"[Wait] Still working on it: '{said}'")
                return said


def _conversation_over(deadline: float) -> bool:
    """
    The window runs from whichever is later: the last command, or the moment Alfred
    stopped talking. Counting from the command alone meant a long answer used up the
    whole window, so the next cough or misheard word sent him straight to standby.
    """
    if voice_engine.is_speaking():
        return False
    return time.time() > max(deadline, voice_engine.get_last_spoken_time() + CONVERSATION_WINDOW)


def main_loop():
    print("\n" + "="*50)
    print(" ALFRED IS ONLINE (VOICE MODE) ".center(50, "="))
    print("="*50)
    print("Say 'Alfred' to wake him up.")
    print("Say 'exit' or press Ctrl+C to end the session.\n")

    # Start the proactive background daemon
    cron_engine.start_cron_daemon()
    security_engine.start_security_daemon()
    context_engine.start_context_daemon()
    import proactive_engine
    proactive_engine.start_proactive_daemon()  # meeting heads-ups, important new mail
    tripwire_engine.start_tripwire_daemon()
    routine_engine.init_default_routines()
    gesture_engine.init_default_gestures()

    # Start Telegram mobile remote bot link (background daemon)
    try:
        import telegram_bot
        threading.Thread(target=telegram_bot.start_telegram_bot_loop, daemon=True, name="TelegramBot").start()
    except Exception as e:
        print(f"[Telegram Bot] Could not initialize: {e}")

    # Pre-warm the LLM in background (eliminates cold-start on first command)
    if hasattr(llm_engine, 'prewarm_model'):
        threading.Thread(target=llm_engine.prewarm_model, daemon=True).start()
    # Common filler lines ("One moment, sir.") play instantly instead of waiting on Kokoro
    def _warm_speech():
        voice_engine.warm_phrase_cache(persona_name=persona_engine.get_active_persona().name)
    threading.Thread(target=_warm_speech, daemon=True, name="SpeechWarmup").start()
    greeting_engine.start()

    # System online indicator (silent boot — speech only triggers when woken up)
    shared.push_state("idle")
    shared.push_log("All systems online. Standing by for wake word.", "System")

    is_active_mode = False
    attentive_deadline = 0.0     # Dynamic conversational follow-up window
    _empty_cmd_streak = 0        # Count consecutive empty/unheard commands

    while True:
        try:
            # ── HALTED CHECK: Stop toggle engaged from the UI ──
            if getattr(shared, 'alfred_halted', False):
                is_active_mode = False
                shared.alfred_awake = False
                stt_engine.close_ear()
                if stt_engine.called_while_muted():
                    shared.set_muted(False)
                    shared.wake_command = ""
                    shared.force_wake = True        # and answer to it
                continue

            # If he's awake, UX state should reflect he is constantly listening
            shared.push_state("idle" if not is_active_mode else "listening")
            
            one_breath = ""     # "Alfred, what's the weather?": the part after his name
            # 1. Background listening (Only run if he's currently asleep)
            if not is_active_mode:
                shared.alfred_awake = False
                persona_engine.go_home()
                stt_engine.close_ear()
                wake_detected = stt_engine.listen_for_wake_word()
                if not wake_detected:
                    continue
                
                # He woke up! Check if specific persona was called
                question = plans_engine.take_question()     # he woke himself, to ask something
                last_wake = "" if question else getattr(shared, 'last_wake_phrase', '').lower()
                if any(w in last_wake for w in ['friday', 'fry day', 'fri day']):
                    persona_engine.switch_persona('friday', for_now=True)
                elif any(w in last_wake for w in ['jarvis', 'tarvis']):
                    persona_engine.switch_persona('jarvis', for_now=True)
                elif any(w in last_wake for w in ['alfred', 'alford', 'elfred', 'alfie']):
                    persona_engine.switch_persona('alfred', for_now=True)

                persona = persona_engine.get_active_persona()
                is_active_mode = True
                shared.alfred_awake = True
                # After his own question only an answer counts, not just anything that is said in the room
                shared.awaiting_first_command = not question
                one_breath, shared.wake_command = shared.wake_command, ""
                attentive_deadline = time.time() + CONVERSATION_WINDOW  # window to issue the first command
                shared.push_state("listening" if one_breath else "speaking")
                
                # Asked something straight away: answer that
                shared.dial_ahead()
                go_on = not question and not one_breath and stt_engine.still_talking()       # no "Sir?" over your words
                if not question and not one_breath and not go_on and greeting_engine.gone_a_while():
                    question = plans_engine.question(persona.honorific, called=True)
                asking_after = "" if one_breath or go_on else question["line"] if question else care_engine.ask_after()
                if one_breath:
                    print(f"[Wake] Asked in one breath: '{one_breath}'")
                    greeting_engine.seen()
                elif go_on:
                    print("[Wake] You were already talking: listening.")
                    greeting_engine.seen()
                elif asking_after:
                    # "How is the headache now, sir?", "How did the DBMS test go?"
                    greeting_engine.seen()
                    if question:
                        plans_engine.asked(question)
                    llm_engine.note_spoken(asking_after)
                    shared.push_log(asking_after, persona.display_name)
                    voice_engine.speak(asking_after)
                else:
                    # "Sir?", or after a few hours something better: written and rendered while he waited
                    greeting = greeting_engine.greet(properly="wake up" in last_wake)
                    if len(greeting.split()) > 4:
                        llm_engine.note_spoken(greeting)
                    shared.push_log(greeting, persona.display_name)
                    shared.push_caption(greeting)
                    voice_engine.speak(greeting)
                    shared.push_caption("")

            # 2. Command listening phase: Capture the actual command
            shared.push_state("listening")
            
            # Check if user already uttered a command during speech playback (Full-Duplex Barge-In)
            import barge_in_engine
            user_input = one_breath
            if not one_breath and barge_in_engine.was_interrupted():
                # Waits until you've finished the sentence you interrupted with, then gives all of it
                interrupted_phrase = barge_in_engine.take_interruption()
                command = barge_in_engine.command_from_interruption(interrupted_phrase)
                if command and not voice_engine.is_self_echo(command):
                    user_input = command
                    attentive_deadline = time.time() + CONVERSATION_WINDOW
                    print(f"[Barge-In] Taking what you said as the next command: '{user_input}'")
                elif command:
                    print(f"[Barge-In] Dropped self-echo interrupt: '{interrupted_phrase}'")

            if not user_input:
                user_input = stt_engine.listen_for_command()
                latency_trace.mark("stt_done")

            if shared.alfred_halted:        # the button, while he was listening: whatever that was, he didn't hear it
                shared.push_caption("")
                continue

            if not user_input.strip():
                # If conversational window has expired with no command, silently enter standby
                if _conversation_over(attentive_deadline):
                    is_active_mode = False
                    shared.alfred_awake = False
                    shared.push_state("idle")
                    print("[Directed Speech] Attentive window expired. Returning to standby.")
                continue

            if voice_engine.is_self_echo(user_input):
                print(f"[Acoustic Echo Rejection] Dropped self-echo: '{user_input}'")
                continue

            # ── Intelligent Directed Speech Filter ──
            # Distinguish user talking to JARVIS vs side conversation / phone call
            is_directed, reason, conf = directed_speech_engine.is_speech_directed(user_input)
            if not is_directed:
                print(f"[Directed Speech] Ignored side-talk ({reason}, conf={conf:.2f}): '{user_input}'")
                # Do NOT push to chat or UI log. Stay completely silent!
                if _conversation_over(attentive_deadline):
                    is_active_mode = False
                    shared.alfred_awake = False
                    shared.push_state("idle")
                continue

            # His name, or the first thing after it: never to be shrugged off as background talk
            shared.said_to_him = bool(one_breath) or reason in ("just_called", "explicit_assistant_name")
            shared.awaiting_first_command = False
            # Speech is confirmed directed to assistant: Refresh conversational window
            attentive_deadline = time.time() + CONVERSATION_WINDOW

            shared.push_log(user_input, "User")
            shared.push_caption(user_input)

            # Direct persona address (e.g., "Friday, what time is it?" or "Hey Jarvis, search the web")
            addressed_target, remaining_cmd = persona_engine.check_direct_address(user_input)
            if addressed_target:
                current_p = persona_engine.get_active_persona()
                if addressed_target != current_p.name:
                    persona_engine.switch_persona(addressed_target, for_now=True)
                if not remaining_cmd.strip():
                    p = persona_engine.get_active_persona()
                    shared.push_state("speaking")
                    if addressed_target == 'friday':
                        reply = f"Hey {p.honorific}, what's the plan?"
                    elif addressed_target == 'jarvis':
                        reply = f"At your service, {p.honorific}."
                    else:
                        reply = f"Alfred here, {p.get_title(USER_NAME)}."
                    shared.push_log(reply, p.display_name)
                    voice_engine.speak(reply)
                    shared.push_caption("")
                    attentive_deadline = time.time() + CONVERSATION_WINDOW
                    continue
                else:
                    user_input = remaining_cmd

            ui_lower = user_input.lower()


            # -- FOCUS MODE (Study Mentor) --
            # Check DEACTIVATE first (because "stop study mode" contains "study mode")
            if any(phrase in ui_lower for phrase in commands.FOCUS_DEACTIVATE):
                if study_mentor.is_active():
                    result = study_mentor.deactivate(speak=False)
                    shared.push_state("speaking")
                    voice_engine.speak(result)
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Focus Mode is not currently active, sir.")
                    shared.push_caption("")
                continue

            if any(phrase in ui_lower for phrase in commands.FOCUS_ACTIVATE):
                if not study_mentor.is_active():
                    result = study_mentor.activate()
                    shared.push_state("speaking")
                    voice_engine.speak(f"Focus Mode engaged, Master {USER_NAME}. I am now monitoring your focus. Distracting applications will be detected and dealt with. Your webcam is active. Do not test me, sir.")
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Focus Mode is already active, sir. I am watching.")
                    shared.push_caption("")
                continue

            # -- LOCKDOWN MODE (only during Focus Mode) --
            if any(phrase in ui_lower for phrase in commands.LOCKDOWN_DEACTIVATE):
                if study_mentor.is_active() and shared.omega_lockdown:
                    result = study_mentor.disengage_lockdown()
                    shared.push_state("speaking")
                    shared.push_log(result, "Alfred")
                    voice_engine.speak(result)
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Lockdown is not currently active, sir.")
                    shared.push_caption("")
                continue

            if any(phrase in ui_lower for phrase in commands.LOCKDOWN_ACTIVATE):
                if study_mentor.is_active():
                    result = study_mentor.engage_lockdown()
                    shared.push_state("speaking")
                    shared.push_log(result, "Alfred")
                    voice_engine.speak(result)
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Lockdown requires Focus Mode to be active first, sir.")
                    shared.push_caption("")
                continue

            # -- HARDCORE MODE (Focus Mode sub-mode) --
            if any(phrase in ui_lower for phrase in commands.HARDCORE_DEACTIVATE):
                if study_mentor.is_active() and study_mentor.is_hardcore():
                    result = study_mentor.disengage_hardcore()
                    shared.push_state("speaking")
                    shared.push_log(result, "Alfred")
                    voice_engine.speak(result)
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Hardcore mode is not currently active, sir.")
                    shared.push_caption("")
                continue

            if any(phrase in ui_lower for phrase in commands.HARDCORE_ACTIVATE):
                if study_mentor.is_active():
                    result = study_mentor.engage_hardcore()
                    shared.push_state("speaking")
                    shared.push_log(result, "Alfred")
                    voice_engine.speak(result)
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Hardcore mode requires Focus Mode to be active first, sir.")
                    shared.push_caption("")
                continue

            # -- PERSONA SWITCHING --
            if any(phrase in ui_lower for phrase in commands.PERSONA_SWITCH) or persona_engine.extract_persona_name(ui_lower):
                target = persona_engine.extract_persona_name(ui_lower)
                if target:
                    persona_engine.switch_persona(target)
                    persona = persona_engine.get_active_persona()
                    shared.push_state("speaking")
                    if target == 'friday':
                        reply = f"F.R.I.D.A.Y. online and ready. What's the plan, {persona.honorific}?"
                    elif target == 'jarvis':
                        reply = f"J.A.R.V.I.S. operational. At your service, {persona.honorific}."
                    else:
                        reply = f"Alfred at your command, {persona.get_title(USER_NAME)}."
                    shared.push_log(reply, persona.display_name)
                    voice_engine.speak(reply)
                    shared.push_caption("")
                else:
                    available = ", ".join(persona_engine.get_persona_names())
                    persona = persona_engine.get_active_persona()
                    shared.push_state("speaking")
                    voice_engine.speak(f"Which persona would you like, {persona.honorific}? Available: {available}.")
                    shared.push_caption("")
                continue


            # -- SENTRY MODE (Vision Engine) --
            if any(phrase in ui_lower for phrase in commands.SENTRY_DEACTIVATE):
                if vision_engine.is_active():
                    vision_engine.stop_vision_daemon()
                    shared.push_state("speaking")
                    voice_engine.speak(f"Sentry Mode disengaged, sir. I have stopped monitoring the room.")
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Sentry Mode is not currently active, sir.")
                    shared.push_caption("")
                continue

            if any(phrase in ui_lower for phrase in commands.SENTRY_ACTIVATE):
                if not vision_engine.is_active():
                    vision_engine.start_vision_daemon()
                    shared.push_state("speaking")
                    voice_engine.speak(f"Sentry Mode engaged, Master {USER_NAME}. I am now watching the room. Any suspicious movement will be reported to you immediately.")
                    shared.push_caption("")
                else:
                    shared.push_state("speaking")
                    voice_engine.speak("Sentry Mode is already active, sir. I am watching.")
                    shared.push_caption("")
                continue

            # -- SCREEN CO-PILOT --
            if any(phrase in ui_lower for phrase in commands.SCREEN_COPILOT_TRIGGERS):
                import screen_copilot
                persona = persona_engine.get_active_persona()
                shared.push_state("speaking")
                _ack = f"Inspecting your screen now, {persona.honorific}."
                shared.push_log(_ack, persona.display_name)
                voice_engine.speak(_ack)
                shared.push_state("processing")
                res = screen_copilot.analyze_screen(user_input)
                shared.push_state("speaking")
                shared.push_log(res["analysis"], persona.display_name)
                shared.push_caption(res["analysis"])
                voice_engine.speak(res["analysis"])
                shared.push_caption("")
                continue

            # -- MEDIA CONTROLS (INSTANT HARDWARE DISPATCH) --
            if any(phrase in ui_lower for phrase in commands.MEDIA_PLAY_PAUSE):
                import media_control
                persona = persona_engine.get_active_persona()
                res = media_control.play_pause()
                shared.push_log(f"Media: {res}", persona.display_name)
                continue

            if any(phrase in ui_lower for phrase in commands.MEDIA_NEXT):
                import media_control
                persona = persona_engine.get_active_persona()
                res = media_control.next_track()
                shared.push_log(f"Media: {res}", persona.display_name)
                continue

            if any(phrase in ui_lower for phrase in commands.MEDIA_PREV):
                import media_control
                persona = persona_engine.get_active_persona()
                res = media_control.previous_track()
                shared.push_log(f"Media: {res}", persona.display_name)
                continue

            if any(phrase in ui_lower for phrase in commands.MEDIA_MUTE):
                import media_control
                persona = persona_engine.get_active_persona()
                res = media_control.toggle_mute()
                shared.push_log(f"Media: {res}", persona.display_name)
                continue

            # -- ACOUSTIC SENTRY EAR --
            if any(phrase in ui_lower for phrase in commands.ACOUSTIC_SENTRY_DEACTIVATE):
                import acoustic_engine
                acoustic_engine.stop_acoustic_daemon()
                persona = persona_engine.get_active_persona()
                shared.push_state("speaking")
                msg = f"Acoustic perimeter ear disarmed, {persona.honorific}."
                shared.push_log(msg, persona.display_name)
                voice_engine.speak(msg)
                shared.push_caption("")
                continue

            if any(phrase in ui_lower for phrase in commands.ACOUSTIC_SENTRY_ACTIVATE):
                import acoustic_engine
                acoustic_engine.start_acoustic_daemon()
                persona = persona_engine.get_active_persona()
                shared.push_state("speaking")
                msg = f"Acoustic sentry ear armed, {persona.honorific}. Monitoring ambient acoustics for anomalies."
                shared.push_log(msg, persona.display_name)
                voice_engine.speak(msg)
                shared.push_caption("")
                continue

            # -- EVENING EXECUTIVE DEBRIEF --
            if any(phrase in ui_lower for phrase in commands.DEBRIEF_TRIGGERS):
                import debrief_engine
                persona = persona_engine.get_active_persona()
                shared.push_state("speaking")
                _ack = f"Synthesizing your executive debrief for today, {persona.honorific}."
                shared.push_log(_ack, persona.display_name)
                voice_engine.speak(_ack)
                debrief_engine.generate_executive_debrief(speak=True)
                continue

            quiet = commands.asks_for_quiet(user_input)
            if quiet:
                line = commands.MUTED.format(sir=persona_engine.get_active_persona().honorific)
                shared.push_log(line, persona_engine.get_active_persona().display_name)
                shared.push_state("speaking")
                shared.push_caption(line)
                voice_engine.speak(line)
                shared.set_muted(True)
                continue

            # Dismissal logic
            if commands.is_whole(user_input, commands.STANDBY_PHRASES):
                # If Focus Mode is active, deactivate it too
                if study_mentor.is_active():
                    study_mentor.deactivate()
                # If Sentry Mode is active, deactivate it too
                if vision_engine.is_active():
                    vision_engine.stop_vision_daemon()
                try:
                    import acoustic_engine
                    if acoustic_engine.is_active():
                        acoustic_engine.stop_acoustic_daemon()
                except Exception:
                    pass
                is_active_mode = False
                shared.alfred_awake = False
                shared.push_log("Entering sleep mode.", "System")
                shared.push_state("speaking")
                _sleep_lines = [
                    "Standing by, sir.",
                    f"Very well, Master {USER_NAME}. I will be here when you need me.",
                    "Going quiet. Wake me when you are ready.",
                    "Understood. Entering standby mode.",
                    f"Rest well, {random.choice(['sir', f'Master {USER_NAME}'])}. I will keep watch.",
                    "Stepping back, sir. Just say the word when you need me again.",
                    "Copy that. Going silent.",
                ]
                voice_engine.speak(random.choice(_sleep_lines))
                shared.push_caption("")
                continue

            if commands.is_whole(user_input, commands.EXIT_PHRASES):
                # The user wants to exit completely
                shared.push_log("Shutting down the application.", "System")
                shared.push_state("speaking")
                _shutdown_lines = [
                    f"Very well, Master {USER_NAME}. Shutting down.",
                    f"Understood, sir. It was a pleasure. Powering off.",
                    f"Goodbye, Master {USER_NAME}. Until next time.",
                    f"Signing off, sir. Take care of yourself.",
                    f"As you wish, {random.choice(['sir', f'Master {USER_NAME}'])}. Going offline.",
                    f"Acknowledged. Shutting all systems down. Goodbye, sir.",
                    f"Until we meet again, Master {USER_NAME}. Goodnight.",
                ]
                voice_engine.speak(random.choice(_shutdown_lines))
                # In the app, close the app: only leaving this loop left him on screen but deaf
                from tools import pc_tools
                if pc_tools.close_him():
                    is_active_mode = shared.alfred_awake = False
                    continue            # it asks first if work is still running, so he may be staying
                sys.exit(0)

            # 3. Get the response from Llama (The Brain)
            shared.push_state("processing")
            sentence_queue = queue.Queue()
            
            def _tts_callback(sentence):
                sentence_queue.put(sentence)
                
            alfred_text_container = [""]
            def _run_llm():
                try:
                    alfred_text_container[0] = llm_engine.generate_response(user_input, tts_callback=_tts_callback, source="voice")
                except Exception as e:
                    print(e)
                sentence_queue.put(None) # EOF marker
                
            llm_thread = threading.Thread(target=_run_llm, daemon=True)
            llm_thread.start()
            
            # Wait for first chunk
            first_chunk = first_words(sentence_queue)
            latency_trace.mark("llm_first")

            if first_chunk is None:
                # LLM errored out without producing any output
                shared.push_caption("")
                shared.push_state("listening")
                llm_thread.join()
                continue
            
            if first_chunk == "[IGNORE]":
                shared.push_caption("")  # what was heard wasn't for him: don't leave it on screen
                shared.push_state("listening")
                llm_thread.join()
                continue

            # 4. Generate the audio and speak it (The Voice) — STREAMING PIPELINE
            shared.push_caption(first_chunk)
            shared.push_state("speaking")
            
            # Smart interrupt system: Vosk detects wake-words/direct address mid-speech
            # and captures what the user said so they don't have to repeat themselves
            _was_interrupted = [False]
            _is_done_speaking = [False]
            _interrupted_text = [""]  # Captured speech during interruption
            
            def _speak_streamed():
                """Use the streaming TTS pipeline for true overlap between generation and playback."""
                voice_engine.speak_streamed(sentence_queue, first_chunk)
                _is_done_speaking[0] = True
                
            speak_thread = threading.Thread(target=_speak_streamed, daemon=True)
            
            speak_thread.start()
            speak_thread.join()

            # You talked over him: he has stopped. Wait for you to finish, and take the whole
            # sentence (not the first few words the keyword spotter caught) as the next command.
            import barge_in_engine
            if barge_in_engine.was_interrupted():
                _was_interrupted[0] = True
                shared.push_caption("")
                shared.push_state("listening")
                _interrupted_text[0] = barge_in_engine.command_from_interruption(
                    barge_in_engine.take_interruption())
            llm_thread.join()
            
            # Finalize log with active persona name
            p = persona_engine.get_active_persona()
            shared.push_log(alfred_text_container[0], p.display_name)
            
            # Clear caption
            shared.push_caption("")
            
            # If interrupted, handle the transition intelligently
            if _was_interrupted[0]:
                shared.push_log("(interrupted)", "System")
                shared.push_state("listening")
                
                # If we captured speech during the interrupt, use it as the next command
                if _interrupted_text[0]:
                    captured = _interrupted_text[0]
                    # Final safety: reject self-echo before sending to LLM
                    if voice_engine.is_self_echo(captured):
                        print(f"[Interrupt] Dropped self-echo captured text: '{captured}'")
                        captured = ""
                if _interrupted_text[0] and captured:
                    print(f"[System] Assistant interrupted. Captured command: '{captured}'")
                    shared.said_to_him = True       # cut in on him, so it was meant for him
                    shared.push_log(captured, "User")
                    shared.push_caption(captured)
                    
                    # Process the captured command immediately
                    shared.push_state("processing")
                    sentence_queue_2 = queue.Queue()
                    
                    def _tts_callback_2(sentence):
                        sentence_queue_2.put(sentence)
                    
                    alfred_text_2 = [""]
                    def _run_llm_2():
                        try:
                            alfred_text_2[0] = llm_engine.generate_response(captured, tts_callback=_tts_callback_2, source="voice")
                        except Exception as e:
                            print(e)
                        sentence_queue_2.put(None)
                    
                    llm_thread_2 = threading.Thread(target=_run_llm_2, daemon=True)
                    llm_thread_2.start()
                    
                    first_chunk_2 = first_words(sentence_queue_2)
                    if first_chunk_2 and first_chunk_2 != "[IGNORE]":
                        shared.push_caption(first_chunk_2)
                        shared.push_state("speaking")
                        voice_engine.speak_streamed(sentence_queue_2, first_chunk_2)
                    
                    llm_thread_2.join()
                    p_active = persona_engine.get_active_persona()
                    shared.push_log(alfred_text_2[0], p_active.display_name)
                    shared.push_caption("")
                    attentive_deadline = time.time() + CONVERSATION_WINDOW
                else:
                    print("[System] Assistant was interrupted. Listening for new command...")
                    attentive_deadline = time.time() + CONVERSATION_WINDOW
                    # Fall through — the loop will continue and listen for their command

        except KeyboardInterrupt:
            p_active = persona_engine.get_active_persona()
            shared.push_log("Shutting down by KeyboardInterrupt.", "System")
            voice_engine.speak(f"Goodbye, {p_active.get_title(USER_NAME)}.")
            sys.exit(0)


        except Exception as e:
            print(f"\n[Error]: {e}")

if __name__ == "__main__":
    main_loop()
