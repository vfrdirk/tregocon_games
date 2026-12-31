import React from 'react';

export default function Privacy() {
  return (
    <div className="card" style={{ maxWidth: 760, margin: '1.5rem auto' }}>
      <h2>Privacy Policy — TregoCon</h2>
      <p className="muted">Last updated: 2026-12-16</p>

      <h3>What we collect</h3>
      <ul>
        <li><strong>Account:</strong> your display name, email address, and (optionally) a phone number. Your phone number is visible only to you and the event organizers, for reaching you about the event or in an emergency. We never text it, publish it, or share it.</li>
        <li><strong>Event participation:</strong> lodging room selections, meal choices, meals you host, and game sessions you join.</li>
        <li><strong>Photos:</strong> images you upload to the shared photo gallery, plus the attendees and games you tag in them.</li>
      </ul>

      <h3>How we use it</h3>
      <p>
        Solely to coordinate TregoCon and send you <strong>event-related notifications</strong> (for example,
        when registration opens, when your account is approved, and occasional announcements leading up to the event).
        We do <strong>not</strong> use your information for marketing or any purpose unrelated to the event.
      </p>

      <h3>Email &amp; Discord</h3>
      <p>
        Email is sent through <strong>Resend</strong>, which handles your name and email address only to deliver
        TregoCon messages: account approval, password resets, booking confirmations and changes, and the
        registration-opening notice. We don't send newsletters or marketing.
      </p>
      <p>
        Organizer announcements are also posted to the group's <strong>Discord</strong> channel. Those posts contain
        only the announcement text, never your personal details. We don't send text messages.
      </p>

      <h3>Sharing</h3>
      <p>We do <strong>not</strong> sell or share your personal data with any third party beyond the email processor above.</p>

      <h3>Photos</h3>
      <p>Uploaded photos are visible to registered users of the site. You may delete your own photos at any time.</p>

      <h3>Retention</h3>
      <p>
        We keep your data through the event and beyond — most attendees want their history carried into the following year's
        TregoCon. You can remove your information at any time with the <strong>"Delete my account"</strong> option in
        your account settings, which removes your profile, event selections, and uploaded photos.
      </p>

      <h3>Contact</h3>
      <p>Questions about your data? Email <a href="mailto:trego.comms@tregocon.games">trego.comms@tregocon.games</a>.</p>
    </div>
  );
}
